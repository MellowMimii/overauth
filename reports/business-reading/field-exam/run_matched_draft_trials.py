#!/usr/bin/env python3
"""Three matched-draft B-stage trials with a shared spend cap per arm/run."""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE.parent / "openproject-17.9.11"))
import reading_iteration as ri  # noqa: E402

sys.path.insert(0, str(BASE))
import run_b_collaboration as protocol  # noqa: E402

MODEL, EFFORT = ri.MODEL, ri.EFFORT
BASE_RUN = BASE / "runs/b-collab-20261213-01"
DRAFT_PATH = BASE_RUN / "submission-single_pass.json"
CAP_USD = 2.00
ROOT = BASE / "runs/matched-draft-20261213-01"
SYSTEM = (
    "你是企业运营核算助手。只根据提供的规则卡、初始记录和已签回单判断。"
    "回单只覆盖明确更正的字段。必须从初始事实重新核算，逐题核验给定初稿，不可默认其正确。"
    "区分已提交记录、草稿、建议及未生效状态。缺少决定性事实时回答‘未知’。"
    "每题给出值、直接支持它的来源编号和简短算式。不得使用外部知识或工具。"
    "只返回符合 JSON schema 的对象。"
)


class Budget:
    def __init__(self, cap):
        self.cap = float(cap)
        self.spent = 0.0
        self.unknown = False
        self.calls = []

    @property
    def remaining(self):
        if self.unknown:
            return 0.0
        return max(0.0, self.cap - self.spent)

    def record(self, row):
        cost = row.get("cost_usd")
        if isinstance(cost, (int, float)):
            self.spent += float(cost)
        else:
            self.unknown = True
        self.calls.append(row)


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(",", ":")).encode()).hexdigest()


def ask_budgeted(budget, stage, system, payload, schema, validate, timeout):
    attempts = []
    for number in (1, 2):
        remaining = budget.remaining
        if remaining < 0.01:
            attempts.append({"stage": stage, "attempt": number, "status": "failed",
                "error_class": "run_budget_exhausted", "budget_remaining_usd": round(remaining, 6)})
            break
        command = ["claude", "-p", "--output-format", "json", "--json-schema", ri.encode(schema),
            "--effort", EFFORT, "--model", MODEL, "--tools", "", "--strict-mcp-config",
            "--mcp-config", '{"mcpServers":{}}', "--setting-sources", "user",
            "--no-session-persistence", "--max-budget-usd", f"{remaining:.6f}",
            "--system-prompt", system]
        call_stage = stage if number == 1 else stage + "_retry"
        if number == 1:
            serialized = ri.encode(payload)
        else:
            serialized = ri.encode({"request": payload,
                "correction": "Return valid JSON matching the schema. Check every required answer ID."})
        row = {"stage": call_stage, "attempt": number, "request_chars": len(serialized),
            "budget_cap_usd": round(remaining, 6)}
        started = time.monotonic()
        try:
            process = subprocess.run(command, input=serialized, text=True, capture_output=True,
                                     timeout=timeout, cwd="/tmp")
        except subprocess.TimeoutExpired:
            row.update(error_class="process_timeout", status="failed")
        except OSError as error:
            row.update(error_class="launch_error", errno=error.errno, status="failed")
        else:
            row.update(returncode=process.returncode, stdout_chars=len(process.stdout),
                       stderr_chars=len(process.stderr))
            try:
                envelope = json.loads(process.stdout)
            except (json.JSONDecodeError, TypeError):
                envelope = {}
            if not isinstance(envelope, dict):
                envelope = {}
            row.update(ri.usage_fields(envelope))
            budget.record(row)
            if process.returncode or envelope.get("is_error"):
                row.update(ri.failure_details(process.stderr + "\n" + str(envelope.get("result", ""))))
                if row.get("cli_subtype") == "error_max_structured_output_retries":
                    row["error_class"] = "structured_output"
            else:
                try:
                    output = envelope.get("structured_output")
                    if not isinstance(output, dict):
                        output = json.loads(envelope.get("result", ""))
                    output = validate(output)
                except (json.JSONDecodeError, TypeError, ri.InvalidReading) as error:
                    row["error_class"] = (str(error) if isinstance(error, ri.InvalidReading)
                                           else "invalid_structured_json")
                else:
                    row.update(status="completed", seconds=round(time.monotonic() - started, 2))
                    attempts.append(row)
                    print(f"{stage}: completed in {row['seconds']}s, used "
                          f"${budget.spent:.3f}/${budget.cap:.2f}", flush=True)
                    return output, attempts
        row.update(status="failed", seconds=round(time.monotonic() - started, 2))
        attempts.append(row)
        print(f"{stage}: {row.get('error_class', 'provider_error')} "
              f"after {row['seconds']}s", flush=True)
        if budget.remaining < 0.01 or row.get("error_class") in {"launch_error", "authentication"}:
            break
    budget.calls.extend(row for row in attempts if row not in budget.calls)
    raise ri.ReadingCallFailed(stage, attempts)


def packet(project):
    result = protocol.packet(project)
    draft = json.loads(DRAFT_PATH.read_text(encoding="utf-8"))
    result["common_B_draft"] = {q["id"]: draft[q["id"]] for q in result["questions"]}
    result["review_instruction"] = "以下是所有条件共同使用的单模型 B 阶段初稿。逐题从资料核验并给出最终答案。"
    return result


def run_single_review(project, round_number, budget):
    full = packet(project)
    schema, validate = protocol.q_schema(full["questions"])
    return ask_budgeted(budget, f"matched_r{round_number}_single_{project}", SYSTEM,
        full, schema, validate, 300)


def make_plan(project, full, round_number, budget):
    case_titles = full["case_titles"]
    questions = {}
    drafts = full["common_B_draft"]
    for question in full["questions"]:
        questions.setdefault(question["case"], []).append({
            "id": question["id"], "question": question["question"],
            "draft_value": drafts[question["id"]]["value"]})
    case_ids = sorted(case_titles)
    schema = ri.object_schema(workers=ri.array_schema(ri.object_schema(
        name=ri.string_schema(48), case_ids=ri.array_schema(ri.string_schema(5), 1, len(case_ids)),
        focus=ri.string_schema(220)), 1, min(4, len(case_ids))))

    def validate(result):
        workers = result.get("workers", [])
        assigned = [case for worker in workers for case in worker["case_ids"]]
        names = [worker["name"] for worker in workers]
        if (sorted(assigned) != case_ids or len(set(assigned)) != len(assigned)
                or len(set(names)) != len(names) or not workers):
            raise ri.InvalidReading("worker_plan_partition")
        return result

    request = {"project": project, "cases": {cid: {"title": case_titles[cid],
        "questions_and_common_draft": questions.get(cid, [])} for cid in case_ids},
        "instruction": "作为 Root，自主决定临时核算 Agent 的数量和案例分组。"
            "依据业务关联将案例分给不同 Agent，每案恰好一次。临时 Agent 不使用固定角色名单。"
            "本步骤只规划，不求解。"}
    result, calls = ask_budgeted(budget, f"matched_r{round_number}_plan_{project}",
        "你是 Root Agent，负责按本次题目的结构创建临时工作分配。", request, schema, validate, 180)
    return {"workers": result["workers"], "calls": calls, "request_sha256": digest(request),
            "plan_source": "root_agent"}


def run_root(project, round_number, budget, outdir):
    full = packet(project)
    try:
        plan = make_plan(project, full, round_number, budget)
    except ri.ReadingCallFailed as error:
        # Fallback preserves coverage if Root's plan cannot be parsed.
        case_ids = sorted(full["case_titles"])
        names = [f"temporary_reader_{i+1}" for i in range(4)]
        plan = {"workers": [{"name": n, "case_ids": case_ids[i::4],
                              "focus": "复核分配案例的草稿和业务事实"}
                             for i, n in enumerate(names)],
                "calls": error.attempts, "plan_source": "deterministic_fallback"}
    project_dir = outdir / f"round-{round_number}" / "root_delegated" / project
    write(project_dir / "plan.json", plan)
    worker_returns = []
    for index, worker in enumerate(plan["workers"], 1):
        scoped = protocol.packet(project, worker["case_ids"])
        scoped["common_B_draft"] = {q["id"]: full["common_B_draft"][q["id"]]
                                    for q in scoped["questions"]}
        schema, validate = protocol.q_schema(scoped["questions"])
        request = {"assignment": worker, "source_packet": scoped,
            "instruction": "逐题检查共同初稿。独立计算分配案例的所有问题，指出初稿错漏后给出最终值、证据和算式。"}
        try:
            answers, calls = ask_budgeted(budget,
                f"matched_r{round_number}_temp_{project}_{index}", SYSTEM,
                request, schema, validate, 300)
        except ri.ReadingCallFailed as error:
            answers, calls = {}, error.attempts
        write(project_dir / f"worker-{index}.json", answers)
        write(project_dir / f"worker-{index}.calls.json", {"calls": calls,
            "request_sha256": digest(request), "model": MODEL, "effort": EFFORT})
        worker_returns.append({"worker": worker["name"], "case_ids": worker["case_ids"],
                               "answers": answers})
    adjudication = {"source_packet": full,
        "root_plan": {k: v for k, v in plan.items() if k != "calls"},
        "temporary_agent_returns": worker_returns,
        "instruction": "你是 Root。对照共同初稿、原始资料和各临时 Agent 的独立复核结果，"
            "裁决分歧并提交全部题目的最终答案。对每项改动回查原始材料。"
            "核验状态更新、保持不变项及算式，不按多数意见投票。"}
    schema, validate = protocol.q_schema(full["questions"])
    try:
        final, calls = ask_budgeted(budget, f"matched_r{round_number}_root_{project}", SYSTEM,
            adjudication, schema, validate, 360)
    except ri.ReadingCallFailed as error:
        final, calls = {}, error.attempts
    write(project_dir / "adjudication.json", {"calls": calls,
        "request_sha256": digest(adjudication), "model": MODEL, "effort": EFFORT})
    write(project_dir / "final.json", final)
    return final


def score_round(outdir, round_number):
    sys.path.insert(0, str(BASE))
    import score
    items = {q: pair for q, pair in score.load_exam("TE").items() if q[3] == "B"}
    baseline = json.loads(DRAFT_PATH.read_text(encoding="utf-8"))
    results = {}
    for arm in ("single_review", "root_delegated"):
        combined = {}
        for project in "TE":
            path = outdir / f"round-{round_number}" / arm / project / "final.json"
            if path.exists():
                combined.update(json.loads(path.read_text(encoding="utf-8")))
        report = score.evaluate(items, combined)
        baseline_report = score.evaluate(items, baseline)
        new = sum(not baseline_report["rows"][qid]["correct"] and row["correct"]
                  for qid, row in report["rows"].items())
        regressed = sum(baseline_report["rows"][qid]["correct"] and not row["correct"]
                        for qid, row in report["rows"].items())
        report_summary = {"correct": report["total"]["correct"],
            "answered": report["total"]["answered"],
            "reference_match": report["total"]["reference_match"],
            "by_project": {p: report["project"][p]["correct"] for p in "TE"},
            "corrected_from_common_draft": new, "regressed_from_common_draft": regressed,
            "wrong_ids": [q for q, row in report["rows"].items() if not row["correct"]]}
        write(outdir / f"round-{round_number}" / f"score-{arm}.json", report)
        results[arm] = report_summary
    for arm in ("single_review", "root_delegated"):
        budget_path = outdir / f"round-{round_number}" / arm / "budget.json"
        if budget_path.exists():
            results[arm]["budget"] = json.loads(budget_path.read_text(encoding="utf-8"))
    return results


def run_arm(outdir, round_number, arm, budget_cap):
    budget = Budget(budget_cap)
    arm_dir = outdir / f"round-{round_number}" / arm
    submissions = {}
    for project in "TE":
        print(f"[round {round_number}/{arm}/{project}] start", flush=True)
        if arm == "single_review":
            try:
                output, calls = run_single_review(project, round_number, budget)
            except ri.ReadingCallFailed as error:
                output, calls = {}, error.attempts
            write(arm_dir / project / "final.json", output)
            write(arm_dir / project / "final.calls.json", {"calls": calls,
                "model": MODEL, "effort": EFFORT})
        else:
            output = run_root(project, round_number, budget, outdir)
        submissions[project] = output
    write(arm_dir / "budget.json", {"cap_usd": budget.cap, "reported_spend_usd": round(budget.spent, 6),
        "remaining_usd": round(budget.remaining, 6), "accounting_unknown": budget.unknown,
        "call_attempts": budget.calls,
        "completed": sum(row.get("status") == "completed" for row in budget.calls),
        "failed": sum(row.get("status") == "failed" for row in budget.calls)})
    return submissions


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", default=ROOT.name)
    parser.add_argument("--budget-usd", type=float, default=CAP_USD)
    args = parser.parse_args()
    outdir = BASE / "runs" / args.run_id
    if outdir.exists() and any(outdir.iterdir()):
        raise SystemExit(f"Refusing to overwrite existing run directory: {outdir}")
    outdir.mkdir(parents=True, exist_ok=True)
    draft = json.loads(DRAFT_PATH.read_text(encoding="utf-8"))
    manifest = json.loads((BASE / "judge/manifest.json").read_text(encoding="utf-8"))
    metadata = {"run_id": args.run_id, "started_utc": datetime.now(timezone.utc).isoformat(),
        "model": MODEL, "effort": EFFORT, "projects": ["T", "E"], "B_items_per_round": 48,
        "rounds": 3, "matched_draft_sha256": digest(draft), "matched_draft_score": "38/48",
        "per_arm_per_round_budget_cap_usd": args.budget_usd,
        "budget_enforcement": "Claude CLI --max-budget-usd on every call with remaining shared cap",
        "tool_use": "disabled in both conditions", "conditions": ["single_review", "root_delegated"],
        "answer_key_visible_to_model": False,
        "frozen_manifest_file_count": len(manifest)}
    write(outdir / "run.json", metadata)
    # Alternate order to reduce consistent order effects across replicas.
    schedules = [("single_review", "root_delegated"),
                 ("root_delegated", "single_review"),
                 ("single_review", "root_delegated")]
    for round_number, order in enumerate(schedules, 1):
        for arm in order:
            run_arm(outdir, round_number, arm, args.budget_usd)
        write(outdir / f"round-{round_number}" / "summary.json",
              score_round(outdir, round_number))
    metadata["finished_utc"] = datetime.now(timezone.utc).isoformat()
    write(outdir / "run.json", metadata)
    print(json.dumps({"run_dir": str(outdir), "rounds": [
        json.loads((outdir / f"round-{r}" / "summary.json").read_text(encoding="utf-8"))
        for r in (1, 2, 3)]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
