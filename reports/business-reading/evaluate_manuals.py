"""Compute results using only saved, complete, independently graded answers."""
from collections import Counter

from manuals import STUDY, RUNS, MODEL, EFFORT, save, load, fingerprint
from manual_answers import entry
from manual_records import items
from manual_judge import calibrate
from review_manuals import SETS, review_path
from review_binding import checked, LABELS


def evaluate(name):
    project, legacy = SETS[name]
    expected = items(project, legacy)
    if not (STUDY / "calibration.json").is_file():
        raise ValueError("Run blind grading before reporting")
    calibrate()
    review = load(review_path(name))
    records = checked(expected, review["records"])
    mapped = [key for batch in review["batches"] for key in batch["keys"].values()]
    if Counter(mapped) != Counter(records.keys()):
        raise ValueError("Missing or duplicate ratings across batches")
    verdicts = {key: {**value, "resolved_refs": expected[key]["resolved_refs"]}
                for key, value in records.items()}
    corrections = STUDY / f"{name}_adjudications.json"
    adjustments = load(corrections) if corrections.exists() else {}
    checked({k: expected[k] for k in adjustments}, adjustments)
    for key, adjustment in adjustments.items():
        verdicts[key]["blind_review"] = records[key]
        verdicts[key].update(adjustment)
    for key, verdict in verdicts.items():
        if verdict["grade"] == "完整" and not verdict["resolved_refs"]:
            raise ValueError(f"{key}: complete without any citations")
    def metrics(rows):
        totals = {}
        for condition in sorted({k.split("/")[0] for k in rows}):
            totals[condition] = {}
            for run in RUNS:
                counts = Counter(v["grade"] for k, v in rows.items()
                                 if k.startswith(f"{condition}/{run}/"))
                totals[condition][run] = {label: counts[label] for label in LABELS}
        return totals
    extractions = {}
    for run in RUNS:
        record = entry(project, run)
        graph = record["business_model"]
        summary = graph["root_review_summary"]
        extractions[run] = dict(status=record["status"], seconds=record["duration_seconds"],
            rules=graph["grounded_rule_count"], plan=graph["root_plan_source"],
            failed_attempts=sum(c.get("status")=="failed" for c in record["model_calls"]),
            **summary)
    result = dict(project=project.name, model=MODEL, effort=EFFORT,
                  review_file=review_path(name).name, reviews_sha256=fingerprint(review),
                  sample_count=len(load(project / "reference.json")["cases"]),
                  answer_count=len(records), answer_metrics=metrics(verdicts),
                  blind_metrics=metrics(records), extraction_runs=extractions,
                  adjudications=adjustments,
                  judge="Independent GLM-5.3 sessions, answer order shuffled and conditions withheld",
                  limitations=["Same model family for answering and grading",
                               "Repeated readings of the same questions",
                               "Public product manuals only"])
    return result, verdicts


if __name__ == "__main__":
    for name in ("openproject", "odoo"):
        result, rows = evaluate(name)
        save(STUDY / f"{name}_evaluation.json", result)
        save(STUDY / f"{name}_reviews.json", rows)
        print(name, result["answer_metrics"])
