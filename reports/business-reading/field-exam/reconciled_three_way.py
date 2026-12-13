#!/usr/bin/env python3
"""Three-way comparison: reconciled v2 vs matched-draft v1 vs single_review vs draft.

Reads saved outputs only; no model calls. Run after run_reconciled_trials.py.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
import score  # noqa: E402

RECONCILED = BASE / "runs/matched-reconciled-20261214-01"
DRAFT = json.loads((BASE / "runs/b-collab-20261213-01/submission-single_pass.json").read_text())
SOURCE_RUNS = [
    ("matched-draft-20261213-01", 1), ("matched-draft-20261213-01", 2),
    ("matched-draft-20261213-01", 3), ("matched-draft-20261213-02", 1),
    ("matched-draft-20261213-02", 2), ("matched-draft-20261213-02", 3),
]


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def main():
    items = {q: pair for q, pair in score.load_exam("TE").items() if q[3] == "B"}
    draft_report = score.evaluate(items, DRAFT)
    draft_correct = {q: row["correct"] for q, row in draft_report["rows"].items()}
    rows = []
    totals = {"v2": 0, "v1": 0, "single": 0, "draft": 0, "sets": 0,
        "v2_gained": 0, "v2_lost": 0, "v2_fixed": 0, "v2_broke": 0,
        "v1_fixed": 0, "single_fixed": 0,
        "v2_fallback": 0, "v2_reader_adopted": 0}
    for source_run, source_round in SOURCE_RUNS:
        set_id = f"{source_run}-r{source_round}"
        v2 = {}
        for project in ("T", "E"):
            v2.update(read(RECONCILED / source_run / f"round-{source_round}"
                / project / "final.json"))
        v1, single = {}, {}
        for project in ("T", "E"):
            root = BASE / "runs" / source_run / f"round-{source_round}"
            v1.update(read(root / "root_delegated" / project / "final.json"))
            single.update(read(root / "single_review" / project / "final.json"))
        reports = {name: score.evaluate(items, answers)
                   for name, answers in (("v2", v2), ("v1", v1), ("single", single))}
        correct = {name: {q: row["correct"] for q, row in report["rows"].items()}
                   for name, report in reports.items()}
        gained = [q for q in items if correct["v2"][q] and not correct["v1"][q]]
        lost = [q for q in items if correct["v1"][q] and not correct["v2"][q]]
        trace = {}
        for project in ("T", "E"):
            trace.update(read(RECONCILED / source_run / f"round-{source_round}"
                / project / "trace.json")["questions"])
        fallback = sum(row["source"] == "draft_fallback" for row in trace.values())
        row = {"set": set_id,
            "v2": sum(correct["v2"].values()), "v1": sum(correct["v1"].values()),
            "single": sum(correct["single"].values()),
            "draft": sum(draft_correct.values()),
            "v2_gained_from_v1": len(gained), "v2_lost_to_v1": len(lost),
            "v2_fallback_questions": fallback,
            "v2_reader_adopted": len(trace) - fallback,
            "gained_ids": gained, "lost_ids": lost}
        rows.append(row)
        totals["sets"] += 1
        for name in ("v2", "v1", "single"):
            totals[name] += sum(correct[name].values())
        totals["draft"] += sum(draft_correct.values())
        totals["v2_gained"] += len(gained)
        totals["v2_lost"] += len(lost)
        totals["v2_fixed"] += sum(correct["v2"][q] and not draft_correct[q] for q in items)
        totals["v2_broke"] += sum(draft_correct[q] and not correct["v2"][q] for q in items)
        totals["v1_fixed"] += sum(correct["v1"][q] and not draft_correct[q] for q in items)
        totals["single_fixed"] += sum(correct["single"][q] and not draft_correct[q] for q in items)
        totals["v2_fallback"] += fallback
        totals["v2_reader_adopted"] += len(trace) - fallback
    print(json.dumps(rows, ensure_ascii=False, indent=1))
    means = {name: round(totals[name] / totals["sets"], 2)
             for name in ("v2", "v1", "single", "draft")}
    print(json.dumps({"means_per_set_of_48": means, "totals": totals}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
