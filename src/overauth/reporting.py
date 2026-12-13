"""Coverage and review records derived from audit reports."""

import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path


_REVIEW_ACTIONS = {
    "permission_expectation_missing": "Record the permission in effect for this actor, resource and action.",
    "unexpected_denial": "Compare the documented grant and account state with the rejection.",
    "needs_test_config": "Complete the missing test configuration and review the intended coverage.",
    "no_routes": "Check the source scope and route inventory.",
    "planning_unavailable": "Review the setup status before assessing coverage.",
    "assigned_without_case": "Review the planning reasons and the worker receipt.",
    "unassigned": "Review whether this interface belongs in the intended coverage.",
    "outside_planning_pool": "Review why this static item was outside the dynamic scope.",
    "invalid_owner_control": "Check the owner test identity and expected baseline response.",
    "unverified_owner_control": "Check whether the receipt establishes a successful owner control.",
    "not_run": "Review why the planned case has no execution receipt.",
    "request_budget_exhausted": "The recorded request budget was exhausted before this case ran.",
    "skipped_request_budget_exhausted": "The recorded request budget was exhausted before this case ran.",
    "execution_error": "Review the recorded execution error.",
    "rejected": "Review the executor's reason for rejecting the case.",
    "skipped_mutation_disabled": "Review the skipped case against the configured test scope.",
    "candidate_requires_manual_review": "Review the available evidence for this case.",
    "inconclusive": "Review which expected evidence is missing.",
    "ambiguous_receipt": "Verify that the case and execution receipt refer to the same test.",
}


def build_coverage_ledger(routes, planning, executed):
    """Record how far each route got in this run."""
    assigned = set(planning.get("assigned_endpoint_ids", []))
    unassigned = set(planning.get("unassigned_endpoint_ids", []))
    planning_status = planning["status"]
    reasons = defaultdict(set)
    for receipt in planning.get("worker_receipts", []):
        if receipt.get("model_error"):
            for endpoint_id in receipt["task"]["endpoint_ids"]:
                reasons[endpoint_id].add("worker_model_error")
        for rejection in receipt.get("rejected_cases", []):
            reasons[rejection["endpoint_id"]].add(rejection["reason"])

    cases = defaultdict(list)
    case_status_counts = Counter()
    # The executor returns one result per processed case, in plan order.
    for index, case in enumerate(planning.get("cases", [])):
        status = executed[index]["status"] if index < len(executed) else "not_run"
        record = {"case_id": case["case_id"], "execution_status": status}
        if status == "not_run":
            record["reason"] = "request_budget_exhausted"
        cases[case["endpoint_id"]].append(record)
        case_status_counts[status] += 1

    endpoints = []
    for route in routes:
        endpoint_id = route["endpoint_id"]
        endpoint_cases = cases.get(endpoint_id, [])
        reasons_for_endpoint = sorted(reasons.get(endpoint_id, ()))
        if planning_status != "planned":
            state = "planning_unavailable"
            reasons_for_endpoint.append(planning_status)
        elif endpoint_cases:
            state = "case_planned"
        elif endpoint_id in assigned:
            state = "assigned_without_case"
            if not reasons_for_endpoint:
                reasons_for_endpoint.append("worker_returned_no_case")
        elif endpoint_id in unassigned:
            state = "unassigned"
            reasons_for_endpoint.append("no_worker_assignment")
        else:
            state = "outside_planning_pool"
        endpoints.append({"endpoint_id": endpoint_id, "method": route["method"],
            "path": route["path"], "static_assessment": route["static_assessment"],
            "planning_state": state, "planning_reasons": reasons_for_endpoint, "cases": endpoint_cases})

    return {"planning_status": planning_status, "setup_gaps": planning.get("setup_gaps", []),
        "endpoint_state_counts": dict(Counter(row["planning_state"] for row in endpoints)),
        "case_status_counts": dict(case_status_counts), "endpoints": endpoints}


def _report_records(report, section, field, required):
    group = report.get(section) if isinstance(report, dict) else None
    rows = group.get(field) if isinstance(group, dict) else None
    if not isinstance(rows, list) or any(not isinstance(row, dict) or any(
            not isinstance(row.get(key), str) for key in required) for row in rows):
        raise ValueError(f"expected Overauth report records in {section}.{field}")
    return rows


def _case_review_reason(receipt):
    status = receipt["status"]
    if status in {"confirmed_unauthorized_read", "confirmed_unauthorized_change", "authorized_access"}:
        return None
    if status in {"blocked_by_target", "inconclusive"}:
        proof = receipt.get("proof")
        proof = proof if isinstance(proof, dict) else {}
        if proof.get("inconclusive_reason") == "permission_expectation_missing":
            return "permission_expectation_missing"
        if proof.get("inconclusive_reason") == "invalid_owner_control":
            return "invalid_owner_control"
        valid = proof.get("owner_control_valid")
        control_status = proof.get("control_status")
        if valid is None and isinstance(control_status, int):
            valid = 200 <= control_status < 300
        if valid is False:
            return "invalid_owner_control"
        if status == "blocked_by_target":
            return None if valid is True else "unverified_owner_control"
    return status


def _review_item(scope, status, reason, references, route=None, case_id=None, reason_codes=None):
    item = {"scope": scope, "status": status, "reason_codes": reason_codes or [reason],
        "next_action": _REVIEW_ACTIONS.get(reason, "Review the recorded case status and its receipt."),
        "source_refs": references}
    if route is not None:
        item.update({key: route[key] for key in ("endpoint_id", "method", "path")})
    if case_id is not None:
        item["case_id"] = case_id
    return item


def build_review_queue(report):
    """List recorded coverage gaps and cases that still need a reviewer."""
    routes = _report_records(report, "asset_graph", "routes", ("endpoint_id", "method", "path", "static_assessment"))
    plans = _report_records(report, "exploration_graph", "planned_cases", ("endpoint_id", "case_id"))
    receipts = _report_records(report, "exploration_graph", "executed_cases", ("case_id", "status"))
    graph = report["exploration_graph"]
    worker_receipts = _report_records(report, "exploration_graph", "worker_receipts", ()) if "worker_receipts" in graph else []
    ledger = report.get("coverage_ledger")
    if ledger is None:
        # Older reports have assignment records but no case-level budget or rejection ledger.
        ledger = build_coverage_ledger(routes, {**graph, "status": graph.get("dynamic_setup_status") or "planned",
            "setup_gaps": graph.get("dynamic_setup_gaps", []), "cases": plans}, receipts)
    endpoints = _report_records({"coverage": ledger}, "coverage", "endpoints",
        ("endpoint_id", "method", "path", "planning_state", "static_assessment"))
    planning_status = ledger.get("planning_status")
    if not isinstance(planning_status, str):
        raise ValueError("expected a planning status in the coverage ledger")

    items = []
    if planning_status not in {"planned", "no_routes"}:
        reference = ("/coverage_ledger/planning_status" if report.get("coverage_ledger") is not None
                     else "/exploration_graph/dynamic_setup_status")
        item = _review_item("run", planning_status, planning_status, [reference])
        if ledger.get("setup_gaps"):
            item["setup_gaps"] = ledger["setup_gaps"]
        items.append(item)
    if not routes:
        items.append(_review_item("run", "no_routes", "no_routes", ["/asset_graph/routes"]))

    route_by_id = {route["endpoint_id"]: route for route in routes}
    case_counts = Counter(case["case_id"] for case in plans)
    receipts_by_case = defaultdict(list)
    for index, receipt in enumerate(receipts):
        receipts_by_case[receipt["case_id"]].append((index, receipt))
    budget_stops = {}
    if report.get("coverage_ledger") is not None:
        budget_stops = {(row["endpoint_id"], case["case_id"]): f"/coverage_ledger/endpoints/{i}/cases/{j}"
                        for i, row in enumerate(endpoints) for j, case in enumerate(row.get("cases", []))
                        if case.get("reason") == "request_budget_exhausted"}
    for index, case in enumerate(plans):
        case_id, endpoint_id = case["case_id"], case["endpoint_id"]
        route = route_by_id.get(endpoint_id, {"endpoint_id": endpoint_id, "method": None, "path": None})
        matches = receipts_by_case[case_id]
        refs = [f"/exploration_graph/planned_cases/{index}"]
        refs.extend(f"/exploration_graph/executed_cases/{i}" for i, _ in matches)
        if case_counts[case_id] > 1 or len(matches) > 1 or any(
                receipt.get("endpoint_id", endpoint_id) != endpoint_id for _, receipt in matches):
            items.append(_review_item("case", "ambiguous_receipt", "ambiguous_receipt", refs, route, case_id))
        elif not matches:
            budget_ref = budget_stops.get((endpoint_id, case_id))
            if budget_ref is not None:
                refs.append(budget_ref)
            reason = "request_budget_exhausted" if budget_ref is not None else "not_run"
            items.append(_review_item("case", "not_run", reason, refs, route, case_id))
        else:
            receipt = matches[0][1]
            reason = _case_review_reason(receipt)
            if reason is not None:
                recorded_status = receipt["status"]
                status = "inconclusive" if recorded_status == "blocked_by_target" else recorded_status
                item = _review_item("case", status, reason, refs, route, case_id)
                if status != recorded_status:
                    item["recorded_status"] = recorded_status
                items.append(item)

    route_refs = {route["endpoint_id"]: f"/asset_graph/routes/{i}" for i, route in enumerate(routes)}
    worker_refs = defaultdict(list)
    for index, receipt in enumerate(worker_receipts):
        for endpoint_id in receipt.get("task", {}).get("endpoint_ids", []):
            worker_refs[endpoint_id].append(f"/exploration_graph/worker_receipts/{index}")
    for index, row in enumerate(endpoints):
        state, endpoint_id = row["planning_state"], row["endpoint_id"]
        if state in {"case_planned", "planning_unavailable"}:
            continue
        if state == "outside_planning_pool" and row["static_assessment"] not in {"candidate", "manual_review"}:
            continue
        if endpoint_id not in route_refs:
            raise ValueError("coverage ledger refers to an endpoint missing from the route inventory")
        refs = [route_refs[endpoint_id], *worker_refs[endpoint_id]]
        if report.get("coverage_ledger") is not None:
            refs.append(f"/coverage_ledger/endpoints/{index}")
        items.append(_review_item("endpoint", state, state, refs, row, reason_codes=row.get("planning_reasons")))

    return {"item_count": len(items), "scope_counts": dict(Counter(item["scope"] for item in items)), "items": items}


def build_review_history(review_id, selections):
    """Collect results for a case matched across reports by a reviewer."""
    if not review_id.strip():
        raise ValueError("review ID must be non-empty")
    history = {"review_id": review_id, "attempts": []}
    seen = set()
    for report_path, case_id in selections:
        path = Path(report_path).expanduser().resolve()
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        attempt_key = (digest, case_id)
        if attempt_key in seen:
            continue

        report = json.loads(raw)
        graph = report.get("exploration_graph") if isinstance(report, dict) else None
        if not isinstance(graph, dict) or any(
                not isinstance(graph.get(key), list) or any(not isinstance(item, dict) for item in graph[key])
                for key in ("planned_cases", "executed_cases")):
            raise ValueError(f"{path}: expected an Overauth audit report with planned and executed cases")

        plans = [case for case in graph["planned_cases"] if case.get("case_id") == case_id]
        if len(plans) != 1:
            raise ValueError(f"{path}: case ID {case_id!r} must identify exactly one planned case")
        endpoint_id, kind = plans[0].get("endpoint_id"), plans[0].get("kind")
        if not endpoint_id or not kind:
            raise ValueError(f"{path}: selected case needs an endpoint ID and kind")
        if seen and (endpoint_id, kind) != (history["endpoint_id"], history["kind"]):
            raise ValueError(f"{path}: selected cases must refer to the same endpoint and kind")

        results = [result for result in graph["executed_cases"] if result.get("case_id") == case_id]
        if len(results) > 1 or any(result.get("endpoint_id", endpoint_id) != endpoint_id for result in results):
            raise ValueError(f"{path}: execution receipt for case ID {case_id!r} is ambiguous")
        status = results[0].get("status") if results else "not_run"
        if not isinstance(status, str) or not status:
            raise ValueError(f"{path}: execution receipt for case ID {case_id!r} has no status")
        history["endpoint_id"] = endpoint_id
        history["kind"] = kind
        attempt = {"source_report": str(path), "report_sha256": digest,
            "case_id": case_id, "execution_status": status}
        review_reason = _case_review_reason(results[0]) if results else "not_run"
        if review_reason is not None:
            attempt["review_reason"] = review_reason
        history["attempts"].append(attempt)
        seen.add(attempt_key)

    return history
