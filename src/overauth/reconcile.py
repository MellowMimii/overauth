from __future__ import annotations

"""Batched Root reconciliation of executed evidence into report findings."""

import concurrent.futures
from collections import defaultdict
import concurrent.futures

from .model import arr, obj


def root_reconcile(model, static, cases, dynamic_results, max_workers=3, batch_size=10):
    evidence_schema = obj({"findings": arr(obj({
        "endpoint_id": {"type": "string", "maxLength": 100},
        "verdict": {"type": "string", "enum": ["dynamically_confirmed", "blocked", "candidate", "inconclusive"]},
        "summary": {"type": "string", "maxLength": 200},
        "case_ids": arr({"type": "string", "maxLength": 80}, 5),
        "evidence_basis": {"type": "string", "maxLength": 220},
    }), batch_size * 4)})
    system = (
        "You are the Root Agent reconciling static source candidates with executed HTTP evidence. A candidate is "
        "dynamically confirmed only when the supplied executor result proves the same protected object's data was "
        "returned across actors, a unique write probe was read back, or an owner read-back proves a protected related "
        "object changed after a child mutation AND the independent local policy for that object expected denial. "
        "authorized_access is legitimate access. Preserve missing policy as inconclusive. HTTP 200, a "
        "static hypothesis, or a worker claim alone is not proof. Use blocked only for receipts with a valid owner "
        "control and a denied test. Preserve inconclusive results. Cite only case_ids "
        "that exist in the execution receipts.")
    valid_case_ids = {item["case_id"] for item in dynamic_results}
    case_results = {item["case_id"]: item for item in dynamic_results}
    # Keep the operator's policy authoritative, including when the model omits a case.
    graded_endpoints = {row.get("endpoint_id") for row in dynamic_results if "permission" in row}
    results_by_endpoint = defaultdict(list)
    for row in dynamic_results:
        if row.get("endpoint_id"):
            results_by_endpoint[row["endpoint_id"]].append(row)
    # Only endpoints with executed receipts need a Root verdict here; planned
    # cases without receipts stay visible through the coverage ledger, and
    # locally graded endpoints are summarized deterministically below.
    relevant = [endpoint for endpoint in static["endpoints"]
                if endpoint["endpoint_id"] not in graded_endpoints
                and results_by_endpoint.get(endpoint["endpoint_id"])]

    def reconcile_batch(number, batch):
        endpoint_ids = {endpoint["endpoint_id"] for endpoint in batch}
        batch_cases = [case for case in cases if case["endpoint_id"] in endpoint_ids]
        batch_case_ids = {case["case_id"] for case in batch_cases}
        batch_results = [row for row in dynamic_results if row.get("case_id") in batch_case_ids]
        return model.ask(f"root_dynamic_reconciliation:batch_{number:02d}", system,
            {"static_routes": [{"endpoint_id": x["endpoint_id"], "path": x["path"],
                "method": x["method"], "static_assessment": x["static_assessment"],
                "reason": x["reason"], "evidence": x["evidence"]} for x in batch],
             "planned_cases": [{"case_id": c["case_id"], "endpoint_id": c["endpoint_id"],
                 "kind": c["kind"], "rationale": c["rationale"],
                 "side_effect_checks": [{"object_alias": item.get("object_alias"),
                     "fields": item.get("fields", []), "action": item.get("action")}
                     for item in c.get("side_effect_checks", [])]} for c in batch_cases],
             "executed_results": [{k: v for k, v in row.items() if k != "permission"}
                                  for row in batch_results]}, evidence_schema, 1400)

    findings = []
    batches = [relevant[index:index + batch_size]
               for index in range(0, len(relevant), batch_size)]
    if batches:
        def run_batch(pair):
            number, batch = pair
            try:
                return reconcile_batch(number, batch), None
            except Exception as error:
                return None, type(error).__name__

        with concurrent.futures.ThreadPoolExecutor(
                max_workers=min(max_workers, len(batches))) as pool:
            receipts = list(pool.map(run_batch, enumerate(batches)))
        for batch, (result, error) in zip(batches, receipts):
            if error is not None:
                # One failed batch degrades to executor-proven outcomes only;
                # the remaining batches keep their Root verdicts.
                findings.extend(_evidence_bound_reconciliation({"endpoints": batch},
                    [row for row in dynamic_results
                     if row.get("endpoint_id") in {e["endpoint_id"] for e in batch}]))
            else:
                findings.extend(_clamp_findings(result, batch, valid_case_ids, case_results))
    findings.extend(_evidence_bound_reconciliation(static, [
        row for row in dynamic_results if row.get("endpoint_id") in graded_endpoints]))
    return findings


def _clamp_findings(result, batch, valid_case_ids, case_results):
    """Accept verdicts only for their own batch's endpoints and proven case evidence."""
    batch_ids = {endpoint["endpoint_id"] for endpoint in batch}
    findings = []
    for finding in result.get("findings", []):
        if finding.get("endpoint_id") not in batch_ids or not isinstance(finding.get("verdict"), str):
            continue
        finding["case_ids"] = [case_id for case_id in finding.get("case_ids", [])
            if case_id in valid_case_ids and
            case_results[case_id].get("endpoint_id") == finding["endpoint_id"]]
        proved = any(case_results[case_id].get("status", "").startswith("confirmed_")
                     for case_id in finding["case_ids"])
        blocked = any(case_results[case_id].get("status") == "blocked_by_target"
                      for case_id in finding["case_ids"])
        if finding["verdict"] == "dynamically_confirmed" and not proved:
            finding["verdict"] = "inconclusive"
        elif finding["verdict"] == "blocked" and not blocked:
            finding["verdict"] = "inconclusive"
        findings.append(finding)
    return findings


def _evidence_bound_reconciliation(static, dynamic_results):
    """Keep proven executor outcomes when the final model reconciliation times out."""
    routes = {item["endpoint_id"]: item for item in static.get("endpoints", [])}
    grouped = defaultdict(list)
    verdicts = {"confirmed_unauthorized_read": "dynamically_confirmed",
        "confirmed_unauthorized_change": "dynamically_confirmed",
        "authorized_access": "authorized", "unexpected_denial": "unexpected_denial",
        "blocked_by_target": "blocked", "candidate_requires_manual_review": "candidate",
        "inconclusive": "inconclusive"}
    for result in dynamic_results:
        verdict = verdicts.get(result.get("status"))
        if verdict and result.get("endpoint_id") in routes:
            grouped[(result["endpoint_id"], verdict)].append(result)
    findings = []
    for (endpoint_id, verdict), cases in grouped.items():
        route = routes[endpoint_id]
        findings.append({"endpoint_id": endpoint_id, "verdict": verdict,
            "summary": f"{route.get('method', 'GET')} {route.get('path', '')}: executor returned {verdict} evidence.",
            "case_ids": [item["case_id"] for item in cases if item.get("case_id")],
            "evidence_basis": "; ".join(item.get("status", "") for item in cases)})
    return findings
