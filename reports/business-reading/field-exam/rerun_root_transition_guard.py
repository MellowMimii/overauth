#!/usr/bin/env python3
"""Development-only Root adjudication check using the same B-stage receipts."""
import hashlib
import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
import run_b_collaboration as protocol
from reading_iteration import ask

RUN = BASE / "runs/b-collab-20261213-01"
OUT = RUN / "root_transition_guard"


def dump(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def digest(obj):
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True,
        separators=(",", ":")).encode()).hexdigest()


def main():
    merged = {}
    for project in "TE":
        folder = RUN / "root_delegated" / project
        packet = protocol.packet(project)
        plan = protocol.read(folder / "plan.json")
        workers = []
        for index, row in enumerate(plan["workers"], 1):
            workers.append({"worker": row["name"], "case_ids": row["case_ids"],
                "submission": protocol.read(folder / f"worker-{index}.json")})
        request = {"source_packet": packet,
            "plan": {k: v for k, v in plan.items() if k != "call_records"},
            "temporary_worker_returns": workers,
            "instruction": "你是 Root。复核每个 Agent 的答案，并独立重算全部 24 题。"
                "对每个数量、余额或预计值题，先列状态变更前后的账目分量，再代入完整公式。"
                "若数量在状态桶之间转移，核对来源桶减少量与目的桶增加量。内部转移对合计的净影响应为零，"
                "除非材料明确记载外部增减。检查转采购、收货、交付、退货、调拨、预留等状态变化是否成对入账。"
                "逐项区分草稿、已提交记录和建议。若 Agent 的数字与台账迁移不守恒，回到原始材料纠正。"
                "完成核对后输出全部问题的最终值、直接来源编号和算式。"}
        schema, validate = protocol.q_schema(packet["questions"])
        output, calls = ask(f"b_collab_root_transition_guard_{project}", protocol.SYSTEM,
            request, schema, validate, timeout=360)
        dump(OUT / project / "final.json", output)
        dump(OUT / project / "calls.json", {"request_sha256": digest(request),
            "model": protocol.MODEL, "effort": protocol.EFFORT, "calls": calls})
        merged.update(output)
    dump(OUT / "submission.json", merged)

    sys.path.insert(0, str(BASE))
    import score
    items = {q: pair for q, pair in score.load_exam("TE").items() if q[3] == "B"}
    report = score.evaluate(items, merged)
    dump(OUT / "score.json", report)
    original = json.loads((RUN / "score-root_delegated.json").read_text(encoding="utf-8"))
    summary = {"guarded_correct": report["total"]["correct"],
        "original_root_correct": original["total"]["correct"],
        "guarded_by_project": {p: report["project"][p]["correct"] for p in "TE"},
        "guarded_wrong_ids": [q for q, row in report["rows"].items() if not row["correct"]],
        "original_wrong_ids": [q for q, row in original["rows"].items() if not row["correct"]],
        "E01B2": merged.get("E01B2"), "E01B3": merged.get("E01B3"),
        "note": "Reuses the original four-per-project worker outputs. This is a targeted, post-analysis development check, not a new blind run."}
    dump(OUT / "summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
