"""Reconstruct provenance and denominators for the frozen OpenProject archive."""

from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent


def load_archive():
    manifest = json.loads((HERE / "manifest.json").read_bytes())
    data = {}
    for key, entry in manifest["inputs"].items():
        path = HERE.parent / "overauth" / "nonlab" / entry["name"]
        raw = path.read_bytes()
        if sha256(raw).hexdigest() != entry["sha256"]:
            raise ValueError(f"Archive changed: {path.name}. Review the snapshot before assigning conclusions.")
        data[key] = json.loads(raw)
    return manifest, data


def provenance(report, rows):
    """Attribute executed rows only. Never give conflicting claims to a worker."""
    plan = report["planning"]
    receipts = plan["worker_receipts"]
    claims = defaultdict(list)
    for worker in receipts:
        source = worker.get("plan_source")
        if source == "deterministic_object_route_fallback":
            label = "fallback"
        elif source is None and not worker.get("model_error"):
            label = "worker"
        else:
            label = "unknown"
        for case in worker["cases"]:
            claims[case["case_id"]].append(label)
    for case in plan.get("coverage_fallback_cases", []):
        claims[case["case_id"]].append("supplement")

    labels = {"root_worker_generated": "worker",
              "matrix_coverage_completion": "script",
              "deterministic_side_effect_completion": "script"}
    counts = Counter()
    case_counts = Counter(row["case_id"] for row in rows)
    for row in rows:
        key = row["case_id"]
        hints = [row.get("execution_origin"), plan.get("case_origins", {}).get(key),
                 plan.get("selected_case_origin")]
        explicit = {labels.get(h, "unknown") for h in hints if h is not None}
        candidates = claims[key]
        label = "unknown"
        if len(candidates) == 1 and (not explicit or explicit == {candidates[0]}):
            label = candidates[0]
        elif not candidates and explicit == {"script"}:
            label = "script"
        counts[label if case_counts[key] == 1 else "unknown"] += 1
    return {
        "workers": len(receipts),
        "timeouts": sum(w.get("model_error") == "TimeoutExpired" for w in receipts),
        "executed": len(rows),
        "origins": {key: counts[key] for key in ("worker", "fallback", "supplement", "script", "unknown")},
    }


def summarize(manifest, data):
    inventory = data["inventory"]["asset_graph"]["routes"]
    assessments = {r["endpoint_id"]: r["static_assessment"] for r in inventory}
    broad, matrix, followup = data["broad"], data["matrix"], data["followup"]
    rows = broad["executed_cases"]
    assigned = set(broad["planning"]["assigned_endpoint_ids"])
    executed = {row["endpoint_id"] for row in rows}
    valid = {row["endpoint_id"] for row in rows if row["proof"].get("owner_control_valid") is True}
    if len(inventory) != len(assessments) or not executed <= assigned <= assessments.keys():
        raise ValueError("Ambiguous inventory or mismatched reporting scopes")
    scopes = {}
    for label in sorted(set(assessments.values())):
        ids = {key for key, value in assessments.items() if value == label}
        scopes[label] = {"inventory": len(ids), "assigned": len(ids & assigned),
                         "executed": len(ids & executed), "valid_baseline": len(ids & valid)}
    scopes["total"] = {"inventory": len(inventory), "assigned": len(assigned),
                       "executed": len(executed), "valid_baseline": len(valid)}
    return {
        **manifest,
        "reviewed_items": {
            "total": 1,
            "confirmed": int(manifest["review"]["count_as_confirmed"]),
            "needs_review": int(manifest["review"]["status"] == "needs_review"),
        },
        "runs": {
            "broad": provenance(broad, rows),
            "matrix": provenance(matrix, matrix["execution"]["results"]),
            "followup": provenance(followup, [followup["execution"]["result"]]),
        },
        "broad_scope": scopes,
        "distinct_method_paths": len({(r["method"], r["path"]) for r in inventory}),
        "broad_kinds": dict(Counter(row["kind"] for row in rows)),
        "broad_outcomes": dict(Counter(row["status"] for row in rows)),
        "matrix_outcomes": dict(Counter(row["status"] for row in matrix["execution"]["results"])),
        "original_labels": {
            "observation": data["observation"]["test"]["confirmed_unauthorized_cross_project_side_effect"],
            "followup": followup["summary"]["confirmed_unauthorized_side_effect"],
        },
    }
