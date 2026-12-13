#!/usr/bin/env python3
"""Run the frozen T/E business-reading comparison with GLM-5.3.

Arms: raw rule cards, a single-model rule graph, and Overauth's Root-planned
temporary-reader graph. The model never receives the answer key or questions
during graph extraction. All run artifacts are written outside the frozen exam.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE.parent / "openproject-17.9.11"))
from reading_iteration import (  # noqa: E402
    ask, object_schema, array_schema, string_schema, InvalidReading,
    ReadingCallFailed, MODEL, EFFORT,
)

REPO = BASE.parents[2]
sys.path.insert(0, str(REPO / "src"))
from overauth import business_model as bm  # noqa: E402
from overauth.engine import Model  # noqa: E402

PROJECTS = ("T", "E")
ARMS = ("raw", "single_graph", "root_multiagent")
SYSTEM_ANSWER = (
    "你是业务规则阅读与运营演算助手。只依据输入材料作答，不得使用外部知识或工具。"
    "规则模型是对产品手册的摘要，交易台账是本题事实；若二者冲突，按题面明确的生效事实处理。"
    "信息不足时填写‘未知’，不要猜。每题都给出要求格式的值、支持该值的资料编号和简短推导。"
    "只返回符合 JSON schema 的对象，键必须是本阶段全部题号。"
)
SYSTEM_GRAPH = (
    "你负责从给定产品规则卡中整理可复用的业务模型。完整保留条件、分支、计算和例外，"
    "不要看到或推测任何具体案例。每条规则均引用支持它的原始规则编号；不要编造规则或编号。"
    "将不同结果分支拆开。只返回符合 JSON schema 的对象。"
)


def read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def sha(value) -> str:
    raw = value if isinstance(value, bytes) else json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def rules_for(project):
    return read(BASE / "paper" / project / "A.json")["rules"]


def rule_documents(project):
    grouped = {}
    for rule in rules_for(project):
        grouped.setdefault(rule["chapter"], []).append(rule)
    sources, line_map = {}, {}
    for chapter, rules in grouped.items():
        name = f"field_exam/{project}/{chapter}.md"
        sources[name] = "\n".join(f"{row['ref']} | {row['text']}" for row in rules)
        line_map[name] = {index: row["ref"] for index, row in enumerate(rules, 1)}
    return sources, line_map


def build_single_graph(project, outdir):
    path = outdir / "graphs" / project / "single_graph.json"
    if path.exists():
        saved = read(path)
        if saved["input_sha256"] != sha(rules_for(project)):
            raise ValueError(f"Cached single graph input changed: {project}")
        return saved
    rules = rules_for(project)
    allowed = {r["ref"] for r in rules}
    schema = object_schema(rules=array_schema(object_schema(
        statement=string_schema(430), refs=array_schema(string_schema(8), 1, 8)), 1, 80))

    def validate(value):
        rows = value.get("rules") if isinstance(value, dict) else None
        if not isinstance(rows, list):
            raise InvalidReading("rules_missing")
        for row in rows:
            if not row["statement"].strip() or not set(row["refs"]) <= allowed:
                raise InvalidReading("invalid_statement_or_reference")
        return value

    result, calls = ask(f"field_exam_single_graph_{project}", SYSTEM_GRAPH,
        {"project": project, "rule_cards": rules,
         "task": "整理一份尽量完整、简洁、可供后续答题使用的规则图。"},
        schema, validate, timeout=360)
    saved = {"project": project, "model": MODEL, "effort": EFFORT,
        "input_sha256": sha(rules), "rules": result["rules"], "calls": calls}
    write(path, saved)
    return saved


def build_root_graph(project, outdir):
    path = outdir / "graphs" / project / "root_multiagent.json"
    if path.exists():
        saved = read(path)
        if saved["input_sha256"] != sha(rules_for(project)):
            raise ValueError(f"Cached multiagent graph input changed: {project}")
        return saved
    docs, line_map = rule_documents(project)
    original_group = bm._source_groups
    grouping_limit = 1400
    # Keep chapter documents as source units, then let Root form autonomous
    # work groups at a documented benchmark granularity. This avoids a one-task
    # run caused by the production 8k-character grouping default on this small exam.
    bm._source_groups = lambda units, max_chars=grouping_limit: original_group(
        units, max_chars=grouping_limit)
    model = Model("claude_cli", model=MODEL, timeout=420, effort=EFFORT)
    started = time.monotonic()
    try:
        graph = bm.extract_business_model(model, [], {}, docs, max_workers=4)
    finally:
        bm._source_groups = original_group
    translated = []
    for rule in graph.get("rules", []):
        refs = []
        for proof in rule.get("evidence", []):
            ref = line_map.get(proof.get("file"), {}).get(proof.get("line"))
            if ref and ref not in refs:
                refs.append(ref)
        translated.append({"statement": rule.get("result", ""), "refs": refs,
            "root_review_status": rule.get("root_review_status"),
            "evidence_status": rule.get("evidence_status")})
    saved = {"project": project, "model": MODEL, "effort": EFFORT,
        "input_sha256": sha(rules_for(project)),
        "grouping_max_chars": grouping_limit,
        "elapsed_seconds": round(time.monotonic() - started, 2),
        "graph": graph, "rules": translated, "calls": model.calls}
    write(path, saved)
    return saved


def schema_for(page):
    is_plan = page["stage"] == "D"
    props = {
        row["id"]: object_schema(
            value=string_schema(100),
            reason=string_schema(500),
            refs=array_schema(string_schema(8), 0, 32))
        for row in page["questions"]
    }
    schema = object_schema(**props)
    required = set(props)

    def validate(value):
        if not isinstance(value, dict) or set(value) != required:
            raise InvalidReading("question_set")
        return value
    return schema, validate


def effective_documents(project, stage):
    if stage == "B":
        a = read(BASE / "paper" / project / "A.json")
        b = read(BASE / "paper" / project / "B.json")
        return {"A": a["documents"], "B": b["documents"]}
    return read(BASE / "paper" / project / f"{stage}.json")["documents"]


def answer_payload(project, stage, arm, graph, a_answers=None):
    page = read(BASE / "paper" / project / f"{stage}.json")
    if arm == "raw":
        model_input = {"rule_cards": rules_for(project)}
    else:
        model_input = {"business_rule_graph": graph["rules"]}
    payload = {"project": project, "stage": stage, "guide": page["guide"],
        "context": page["context"], "business_model": model_input,
        "cases": page["cases"], "documents": effective_documents(project, stage),
        "questions": page["questions"],
        "format_guide": "refs 填原始资料编号；整数与编号集也按题面格式填。无法确定写‘未知’。"}
    if stage == "B":
        payload["earlier_submission"] = a_answers or {}
        payload["instruction"] = "先结合 A 阶段已封存答案、A 的台账与本阶段回单，重新核验 A 的两问并完成新问。"
    return payload


def run_answers(project, arm, graph, outdir):
    arm_dir = outdir / "answers" / arm / project
    accumulated = {}
    stage_calls = []
    a_path = arm_dir / "A.json"
    if a_path.exists():
        accumulated.update(read(a_path))
    failures = []
    for stage in "ABCD":
        result_path = arm_dir / f"{stage}.json"
        if result_path.exists():
            output = read(result_path)
            if stage == "A":
                accumulated.update(output)
            elif stage in "CD":
                pass
            continue
        if stage == "B" and not a_path.exists():
            failures.append({"stage": "B", "error": "A stage unavailable; sequential state missing"})
            continue
        page = read(BASE / "paper" / project / f"{stage}.json")
        schema, validate = schema_for(page)
        payload = answer_payload(project, stage, arm, graph,
            {qid: accumulated[qid] for qid in accumulated if qid.startswith(project) and qid[3] == "A"})
        request_hash = sha([SYSTEM_ANSWER, payload, schema])
        try:
            output, calls = ask(f"field_exam_{arm}_{project}_{stage}", SYSTEM_ANSWER,
                payload, schema, validate, timeout=420)
        except ReadingCallFailed as error:
            failure = {"stage": stage, "request_sha256": request_hash,
                "model": MODEL, "calls": error.attempts}
            write(arm_dir / f"{stage}.failure.json", failure)
            failures.append(failure)
            if stage == "A":
                # B is sequential and cannot be meaningfully reconstructed.
                continue
            continue
        output_row = {"stage": stage, "request_sha256": request_hash,
            "model": MODEL, "effort": EFFORT, "calls": calls}
        write(arm_dir / f"{stage}.calls.json", output_row)
        write(result_path, output)
        if stage == "A":
            accumulated.update(output)
        stage_calls.append(output_row)
    merged = {}
    for stage in "ABCD":
        p = arm_dir / f"{stage}.json"
        if p.exists():
            merged.update(read(p))
    write(arm_dir / "submission.json", merged)
    if failures:
        write(arm_dir / "failures.json", failures)
    return merged


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", default=datetime.now().strftime("formal-te-%Y%m%d-%H%M%S"))
    parser.add_argument("--run-root", type=Path, default=BASE / "runs")
    parser.add_argument("--projects", default="TE", choices=("TE",))
    args = parser.parse_args()
    outdir = args.run_root / args.run_id
    outdir.mkdir(parents=True, exist_ok=True)
    if any((outdir / "answers" / arm / p / "submission.json").exists()
           for arm in ARMS for p in PROJECTS):
        raise SystemExit(f"Run directory already contains finalized answers: {outdir}")

    input_hashes = {f"{p}/{s}.json": sha(read(BASE / "paper" / p / f"{s}.json"))
        for p in PROJECTS for s in "ABCD"}
    metadata = {"run_id": args.run_id, "started_utc": datetime.now(timezone.utc).isoformat(),
        "projects": list(PROJECTS), "arms": list(ARMS), "model": MODEL,
        "effort": EFFORT, "answer_timeout_seconds": 420,
        "answer_tooling": "claude CLI; tools disabled; no session persistence",
        "question_count": 120, "score_item_count": 120,
        "input_hashes": input_hashes,
        "protocol": "A/B sequential per arm; C/D independent; answer key withheld from model calls",
        "comparison_note": "Natural pipeline cost is measured, not normalized; every arm receives the same frozen case facts, questions, model name and answer schema. Graph arms receive graphs extracted only from A-stage rule cards."}
    write(outdir / "run.json", metadata)

    reports = {}
    for project in PROJECTS:
        print(f"[{project}] extracting single-model graph", flush=True)
        single = build_single_graph(project, outdir)
        print(f"[{project}] extracting Overauth Root/temporary-agent graph", flush=True)
        multi = build_root_graph(project, outdir)
        reports[project] = {"single_graph_rule_count": len(single["rules"]),
            "root_multiagent_rule_count": len(multi["rules"]),
            "root_plan_source": multi["graph"].get("root_plan_source"),
            "worker_count": multi["graph"].get("worker_count"),
            "root_review_summary": multi["graph"].get("root_review_summary")}
        for arm, graph in (("raw", None), ("single_graph", single), ("root_multiagent", multi)):
            print(f"[{project}/{arm}] answering A-D", flush=True)
            run_answers(project, arm, graph, outdir)
    metadata["finished_utc"] = datetime.now(timezone.utc).isoformat()
    metadata["graph_summary"] = reports
    write(outdir / "run.json", metadata)
    print(json.dumps({"run_dir": str(outdir), "graphs": reports}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
