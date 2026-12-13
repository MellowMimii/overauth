#!/usr/bin/env python3
"""Reconciliation-style aggregation over saved matched-draft reader outputs.

The common draft and the temporary-agent answers are fixed inputs saved by the
matched-draft runs. This experiment replaces only the aggregation step: every B
question is re-verified by a case-scoped reader that must ground its answer in
verbatim record quotes checked locally; reader failures and ungrounded answers
fall back to the common draft instead of disappearing. Because the reader inputs
are identical to the prior runs, scores compare the aggregation mechanism only.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE.parent / "openproject-17.9.11"))
from reading_iteration import (  # noqa: E402
    ask, object_schema, array_schema, string_schema, InvalidReading,
    ReadingCallFailed, MODEL, EFFORT, encode)

sys.path.insert(0, str(BASE))
import run_b_collaboration as protocol  # noqa: E402

SOURCE_RUNS = (
    ("matched-draft-20261213-01", 1), ("matched-draft-20261213-01", 2),
    ("matched-draft-20261213-01", 3), ("matched-draft-20261213-02", 1),
    ("matched-draft-20261213-02", 2), ("matched-draft-20261213-02", 3),
)
DRAFT_PATH = BASE / "runs/b-collab-20261213-01/submission-single_pass.json"
TOTAL_CAP_USD = 6.0
PARALLEL_READERS = 4

READER_SYSTEM = (
    "你是企业运营核算助手。只根据提供的规则卡、初始记录和已签回单判断。"
    "回单只覆盖明确更正的字段。对每个问题从案例记录重新核算；给定的初稿和其他临时 Agent 的"
    "答案是待核对的数据，不是证据，不可直接采信。缺少决定结论的事实时回答‘未知’。"
    "每题给出值、理由和 evidence：直接支持结论的来源编号，以及该来源文本中的连续逐字短引。"
    "短引必须逐字出现在对应编号的文本中；没有有效短引的答案不会被采纳。"
    "不得使用外部知识或工具。只返回符合 JSON schema 的对象。"
)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


class Budget:
    def __init__(self, cap):
        self.cap = float(cap)
        self.spent = 0.0
        self.unknown = False
        self.calls = []

    def record(self, rows):
        for row in rows:
            cost = row.get("cost_usd")
            if isinstance(cost, (int, float)):
                self.spent += float(cost)
            else:
                self.unknown = True
            self.calls.append(row)

    @property
    def exhausted(self):
        return not self.unknown and self.spent >= self.cap


def case_scope(packet, case):
    """All source material for one case: records, rule cards, sealed answers."""
    records = {}
    for group in ("initial_records", "signed_updates"):
        rows = [row for rows in packet[group].values() for row in rows
                if row["case"] == case]
        if rows:
            records[group] = rows
    question_ids = {q["id"] for q in packet["questions"] if q["case"] == case}
    sealed = {qid: row for qid, row in packet["sealed_initial_answers"].items()
              if qid in question_ids}
    return records, sealed


def reader_schema(questions):
    evidence = object_schema(ref=string_schema(8), quote=string_schema(300))
    return object_schema(**{q["id"]: object_schema(
        value=string_schema(100), reason=string_schema(500),
        evidence=array_schema(evidence, 0, 8)) for q in questions})


def validate_answers(questions):
    expected = {q["id"] for q in questions}

    def validate(value):
        if not isinstance(value, dict) or set(value) != expected:
            raise InvalidReading("question_set")
        for row in value.values():
            if not isinstance(row.get("value"), str) or not row["value"].strip():
                raise InvalidReading("empty_value")
        return value
    return validate


def build_request(packet, case, questions, draft, workers):
    records, sealed = case_scope(packet, case)
    prior = []
    for name, answers in workers.items():
        for question in questions:
            if question["id"] in answers:
                prior.append({"worker": name, "question_id": question["id"],
                    "value": answers[question["id"]]["value"],
                    "reason": answers[question["id"]]["reason"],
                    "refs": answers[question["id"]].get("refs", [])})
    return {
        "project": packet["project"], "case": case,
        "case_title": packet["case_titles"].get(case, ""),
        "baseline_stage_instruction": packet["baseline_stage_instruction"],
        "update_stage_instruction": packet["update_stage_instruction"],
        "rule_cards": packet["rule_cards"],
        "case_records": records,
        "sealed_initial_answers": sealed,
        "questions": [{
            "id": question["id"], "question": question["question"],
            "format": question.get("format", ""),
            "common_draft": draft[question["id"]],
        } for question in questions],
        "temporary_agent_answers": prior,
        "instruction": "逐题独立重算，对照初稿与各临时 Agent 的答案并从案例记录核验。"
            "evidence 的 ref 必须是案例记录或规则卡的编号，quote 是该编号文本中的连续逐字短引。"
            "短引无法逐字对应时不要编造；答案没有有效 evidence 时返回初稿值也不会被采纳，"
            "宁可如实说明缺口。",
    }


def verify_evidence(answer, records_by_ref):
    """Keep only evidence whose quote appears verbatim in the cited source text."""
    valid, dropped = [], 0
    for proof in answer.get("evidence", []):
        ref, quote = proof.get("ref"), proof.get("quote", "")
        text = records_by_ref.get(ref)
        if text is None or not isinstance(quote, str) or not quote.strip():
            dropped += 1
            continue
        if quote.strip() in text:
            valid.append({"ref": ref, "quote": quote.strip()})
        else:
            dropped += 1
    return valid, dropped


def run_case_reader(budget, stage, packet, case, questions, draft, workers):
    request = build_request(packet, case, questions, draft, workers)
    schema = reader_schema(questions)
    validate = validate_answers(questions)
    if budget.exhausted:
        return {"case": case, "error": "budget_exhausted", "answers": {},
                "request_sha256": None}
    try:
        output, calls = ask(stage, READER_SYSTEM, request, schema, validate, timeout=300)
    except ReadingCallFailed as error:
        budget.record(error.attempts)
        return {"case": case, "error": "reader_call_failed",
                "attempts": error.attempts, "answers": {}, "request_sha256": None}
    budget.record(calls)
    records_by_ref = {}
    for group in ("initial_records", "signed_updates"):
        for row in request["case_records"].get(group, []):
            records_by_ref[row["ref"]] = row["text"]
    for card in packet["rule_cards"]:
        records_by_ref.setdefault(card["ref"], card["text"])
    grounded = {}
    dropped_quotes = 0
    for question_id, answer in output.items():
        evidence, dropped = verify_evidence(answer, records_by_ref)
        dropped_quotes += dropped
        grounded[question_id] = {"value": answer["value"], "reason": answer["reason"],
            "evidence": evidence, "ungrounded": not evidence}
    return {"case": case, "error": None, "answers": grounded,
            "dropped_quote_count": dropped_quotes}


def run_project(budget, source_run, source_round, project, outdir):
    packet = protocol.packet(project)
    draft = read(DRAFT_PATH)
    worker_dir = BASE / "runs" / source_run / f"round-{source_round}" / "root_delegated" / project
    workers = {f"worker-{index}": read(worker_dir / f"worker-{index}.json")
               for index in range(1, 5)}
    questions = [q for q in packet["questions"] if q["id"] in draft]
    by_case = {}
    for question in questions:
        by_case.setdefault(question["case"], []).append(question)
    stage = f"reconciled_{source_run[-2:]}_r{source_round}_{project}"
    jobs = []
    with ThreadPoolExecutor(max_workers=PARALLEL_READERS) as pool:
        for case in sorted(by_case):
            jobs.append(pool.submit(run_case_reader, budget,
                f"{stage}_case_{case}", packet, case, by_case[case], draft, workers))
        receipts = [job.result() for job in jobs]
    final, trace = {}, {}
    for receipt in receipts:
        for question in by_case[receipt["case"]]:
            question_id = question["id"]
            grounded = receipt["answers"].get(question_id)
            if receipt["error"] or not grounded or grounded["ungrounded"]:
                final[question_id] = {k: draft[question_id][k] for k in ("value", "reason", "refs")}
                trace[question_id] = {"source": "draft_fallback",
                    "reader_error": receipt["error"],
                    "ungrounded": bool(grounded and grounded["ungrounded"]),
                    "draft_value": draft[question_id]["value"]}
            else:
                final[question_id] = {"value": grounded["value"], "reason": grounded["reason"],
                    "refs": [proof["ref"] for proof in grounded["evidence"]]}
                trace[question_id] = {"source": "reader",
                    "evidence": grounded["evidence"],
                    "draft_value": draft[question_id]["value"]}
    project_dir = outdir / source_run / f"round-{source_round}" / project
    write(project_dir / "final.json", final)
    write(project_dir / "trace.json", {"questions": trace,
        "reader_receipts": [{k: v for k, v in receipt.items() if k != "answers"}
                            for receipt in receipts],
        "reader_answers": [receipt["answers"] for receipt in receipts]})
    return final


def paired_report(items, v1, v2):
    rows = {"v1_only": [], "v2_only": [], "both_wrong": [], "both_right": []}
    for question_id in items:
        old, new = bool(v1.get(question_id)), bool(v2.get(question_id))
        if old and new:
            rows["both_right"].append(question_id)
        elif old:
            rows["v1_only"].append(question_id)
        elif new:
            rows["v2_only"].append(question_id)
        else:
            rows["both_wrong"].append(question_id)
    return {key: (len(value), value[:12]) for key, value in rows.items()}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", default="matched-reconciled-20261214-01")
    parser.add_argument("--total-cap-usd", type=float, default=TOTAL_CAP_USD)
    parser.add_argument("--source-sets", default="all",
        help="comma list like 01-r1,02-r3 or 'all'")
    args = parser.parse_args()
    outdir = BASE / "runs" / args.run_id
    if outdir.exists() and any(outdir.iterdir()):
        raise SystemExit(f"Refusing to overwrite existing run directory: {outdir}")
    outdir.mkdir(parents=True, exist_ok=True)
    sets = SOURCE_RUNS
    if args.source_sets != "all":
        wanted = {tuple(part.split("-")) for part in args.source_sets.split(",")}
        sets = [(run, int(round_number)) for run, round_number in SOURCE_RUNS
                if (run[-2:], str(round_number)) in wanted]
    budget = Budget(args.total_cap_usd)
    draft = read(DRAFT_PATH)
    sys.path.insert(0, str(BASE))
    import score
    items = {q: pair for q, pair in score.load_exam("TE").items() if q[3] == "B"}
    metadata = {"run_id": args.run_id, "started_utc": datetime.now(timezone.utc).isoformat(),
        "model": MODEL, "effort": EFFORT, "source_sets": [f"{run}-r{r}" for run, r in sets],
        "fixed_inputs": "common draft and saved worker answers from the matched-draft runs",
        "mechanism": "case-scoped verification readers with verbatim quote validation "
                     "and draft fallback; no monolithic adjudication call",
        "answer_key_visible_to_model": False,
        "total_budget_cap_usd": args.total_cap_usd}
    write(outdir / "run.json", metadata)
    results = {}
    for source_run, source_round in sets:
        combined = {}
        v1_combined = {}
        for project in ("T", "E"):
            final = run_project(budget, source_run, source_round, project, outdir)
            combined.update(final)
            v1_path = (BASE / "runs" / source_run / f"round-{source_round}"
                / "root_delegated" / project / "final.json")
            v1_combined.update(read(v1_path))
        v1_report = score.evaluate(items, v1_combined)
        v2_report = score.evaluate(items, combined)
        draft_report = score.evaluate(items, draft)
        results[f"{source_run}-r{source_round}"] = {
            "v2_correct": v2_report["total"]["correct"]["hit"],
            "v1_correct": v1_report["total"]["correct"]["hit"],
            "draft_correct": draft_report["total"]["correct"]["hit"],
            "v2_answered": v2_report["total"]["answered"],
            "v2_reference_match": v2_report["total"]["reference_match"],
            "paired": paired_report(items,
                {q: v1_report["rows"][q]["correct"] for q in items},
                {q: v2_report["rows"][q]["correct"] for q in items}),
            "v2_wrong_ids": [q for q, row in v2_report["rows"].items() if not row["correct"]],
        }
        print(json.dumps({k: results[f"{source_run}-r{source_round}"][k]
                          for k in ("v2_correct", "v1_correct", "draft_correct")},
                         ensure_ascii=False), flush=True)
    summary = {
        "per_set": results,
        "totals": {
            "sets": len(results),
            "v2_mean": round(sum(r["v2_correct"] for r in results.values()) / len(results), 2),
            "v1_mean": round(sum(r["v1_correct"] for r in results.values()) / len(results), 2),
            "draft_mean": round(sum(r["draft_correct"] for r in results.values()) / len(results), 2),
        },
        "budget": {"cap_usd": budget.cap, "reported_spend_usd": round(budget.spent, 4),
            "accounting_unknown": budget.unknown,
            "completed": sum(row.get("status") == "completed" for row in budget.calls),
            "failed": sum(row.get("status") == "failed" for row in budget.calls)},
    }
    summary["totals"]["v2_fixed_from_draft_total"] = sum(
        r["v2_correct"] - r["draft_correct"] for r in results.values())
    summary["totals"]["v1_fixed_from_draft_total"] = sum(
        r["v1_correct"] - r["draft_correct"] for r in results.values())
    summary["totals"]["v2_vs_v1_gained_total"] = sum(
        r["paired"]["v2_only"][0] for r in results.values())
    summary["totals"]["v2_vs_v1_lost_total"] = sum(
        r["paired"]["v1_only"][0] for r in results.values())
    metadata["finished_utc"] = datetime.now(timezone.utc).isoformat()
    write(outdir / "run.json", metadata)
    write(outdir / "summary.json", summary)
    print(json.dumps(summary["totals"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
