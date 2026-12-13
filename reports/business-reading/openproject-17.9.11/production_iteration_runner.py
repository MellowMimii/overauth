#!/usr/bin/env python3
"""Run the frozen OpenProject cases through Overaudit's production extractor."""
from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from overauth.business_model import extract_business_model
from overauth.engine import Model, make_units
import revised_pipeline_runner as benchmark


OUT = Path(__file__).parent
DEFAULT_RESULT = OUT / "production_iteration_results.json"
MODEL_NAME = benchmark.MODEL_NAME
EFFORT = benchmark.EFFORT
MAX_WORKERS = 3


def save(path, result):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8")
    temporary.replace(path)


def load_or_create(path, sources):
    if path.exists():
        result = json.loads(path.read_text(encoding="utf-8"))
        if (result["model"], result["effort"], result["reference_sha256"],
                result["source_sha256"]) != (
                MODEL_NAME, EFFORT, benchmark.sha(json.dumps(
                    benchmark.REFERENCE, ensure_ascii=False, sort_keys=True)),
                benchmark.sha(json.dumps(sources, ensure_ascii=False, sort_keys=True))):
            raise ValueError("Existing result belongs to a different frozen benchmark")
        return result
    return {
        "title": "OpenProject production multi-agent business-model iteration",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "model": MODEL_NAME,
        "effort": EFFORT,
        "repeats": 3,
        "max_workers": MAX_WORKERS,
        "reference_sha256": benchmark.sha(json.dumps(
            benchmark.REFERENCE, ensure_ascii=False, sort_keys=True)),
        "source_sha256": benchmark.sha(json.dumps(sources, ensure_ascii=False, sort_keys=True)),
        "business_model_runs": {},
        "conditions": {},
        "excluded_runs": {},
    }


def run_one(model, sources, run_name, result, path):
    started = time.monotonic()
    call_start = len(model.calls)
    units = make_units(sources, max_chars=12000)
    graph = extract_business_model(model, units, {}, sources, MAX_WORKERS)
    extraction = {
        "status": graph["status"],
        "duration_seconds": round(time.monotonic() - started, 2),
        "model_calls": model.calls[call_start:],
        "business_model": graph,
    }
    result["business_model_runs"][run_name] = extraction
    save(path, result)
    print(f"{run_name} extraction: {graph['status']} in "
          f"{extraction['duration_seconds']:.1f}s, "
          f"workers={graph['worker_count']}, "
          f"grounded_rules={graph['grounded_rule_count']}", flush=True)

    receipts = graph.get("worker_receipts", [])
    errors = [receipt.get("error") for receipt in receipts if receipt.get("error")]
    if graph.get("grounded_rule_count", 0) == 0 or errors:
        result["excluded_runs"][run_name] = {
            "reason": "business_model_worker_failed_or_no_cited_rules",
            "worker_errors": errors,
            "root_review_summary": graph.get("root_review_summary", {}),
        }
        save(path, result)
        print(f"{run_name}: dynamic answer phase skipped: {errors or 'no cited rules'}", flush=True)
        return

    for condition, with_excerpts in (
            ("production_graph", False),
            ("production_graph_plus_sources", True)):
        condition_runs = result["conditions"].setdefault(condition, {})
        if run_name in condition_runs:
            continue
        material = benchmark.graph_material(graph, sources, with_excerpts)
        try:
            condition_runs[run_name] = benchmark.call_answers(
                model, condition, run_name, material)
        except Exception as error:
            condition_runs[run_name] = {
                "status": "failed", "error": f"{type(error).__name__}: {str(error)[:300]}",
            }
        save(path, result)
        print(f"{condition}: {condition_runs[run_name]['status']}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--output", type=Path, default=DEFAULT_RESULT)
    args = parser.parse_args()
    if not 1 <= args.rounds <= 3:
        parser.error("--rounds must be from 1 to 3")

    sources = benchmark.selected_document_sources()
    raw_material = benchmark.raw_document_material()
    historical_raw = benchmark.HISTORICAL["conditions"]["A_raw_documents"]["run_1"]
    if benchmark.sha(raw_material) != historical_raw["input_sha256"]:
        raise ValueError("Frozen OpenProject manuals differ from the historical comparison")

    result = load_or_create(args.output, sources)
    model = Model("claude_cli", model=MODEL_NAME, timeout=240, effort=EFFORT)
    for number in range(1, args.rounds + 1):
        run_name = f"run_{number}"
        if run_name not in result["business_model_runs"]:
            run_one(model, sources, run_name, result, args.output)
        else:
            print(f"skip existing {run_name}", flush=True)
    print(f"saved {args.output}", flush=True)


if __name__ == "__main__":
    main()
