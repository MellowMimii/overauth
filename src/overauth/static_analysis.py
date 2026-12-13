from __future__ import annotations

"""Root-planned static source analysis producing the endpoint graph."""

from collections import defaultdict
from pathlib import Path

from .business_model import planning_context
from .model import arr, obj
from .sources import _citation_valid, _openapi_route_inventory, _python_route_inventory, _route_shape, _stable_endpoint_id


def static_analysis(model, units, sources, max_workers, business_model=None, business_sources=None):
    # Ask Root to assign compact source groups instead of hundreds of
    # individual file/chunk ids. The worker still receives the original units
    # with exact file paths and line numbers, while Root's planning schema and
    # response stay small enough for large repositories.
    business_sources = business_sources if business_sources is not None else sources
    source_groups, current_group, current_size = [], [], 0
    for unit in units:
        unit_size = len(unit["source"])
        if current_group and current_size + unit_size > 90000:
            source_groups.append(current_group)
            current_group, current_size = [], 0
        current_group.append(unit)
        current_size += unit_size
    if current_group:
        source_groups.append(current_group)
    group_map = {f"source_group_{index + 1:03d}": group
                 for index, group in enumerate(source_groups)}
    group_ids = list(group_map)
    plan_schema = obj({"workers": arr(obj({"name": {"type": "string", "maxLength": 48},
        "group_ids": arr({"type": "string", "enum": group_ids}, len(group_ids)),
        "focus": {"type": "string", "maxLength": 200}}), max_workers)})
    root_error = None
    source_plan_timeout = getattr(model, "timeout", 240)
    if not isinstance(source_plan_timeout, (int, float)):
        source_plan_timeout = 240
    model.timeout = min(source_plan_timeout, 150)
    try:
        def module_name(file_name):
            parts = Path(file_name).parts
            return "/".join(parts[:4]) if len(parts) > 4 else "/".join(parts)

        plan = model.ask("source_root_plan",
            "You are the Root Agent for a source-first authorization assessment. Assign every source group exactly once "
            "to temporary workers. Create workers dynamically from the code layout; do not assume fixed agent roles. "
            "Use each group's module summary to group related routes and shared authorization helpers. "
            "Do not treat tests, comments, or documentation as proof. Prioritize caller identity, object ownership, "
            "tenant boundaries, property authorization, and multi-step state changes.",
            {"source_groups": [{"id": group_id,
                "modules": {module: sum(1 for unit in group
                                         if module_name(unit["file"]) == module)
                            for module in sorted({module_name(unit["file"]) for unit in group})},
                "unit_count": len(group),
                "source_characters": sum(len(unit["source"]) for unit in group)}
                for group_id, group in group_map.items()],
             "business_context": planning_context(business_model or {}, sources=business_sources)},
            plan_schema, 1100)
    except Exception as error:
        root_error = type(error).__name__
        plan = {"workers": []}
    finally:
        model.timeout = source_plan_timeout
    tasks = plan.get("workers", [])
    assigned = [group_id for task in tasks for group_id in task.get("group_ids", [])]
    if (not tasks or sorted(assigned) != sorted(group_ids) or len(assigned) != len(set(assigned))
            or any(not task.get("name", "").strip() or not task.get("focus", "").strip()
                   for task in tasks)):
        worker_count = min(max_workers, len(group_ids))
        tasks = [{"name": f"source_worker_{index + 1}", "group_ids": [], "unit_ids": [],
            "focus": "Trace routes, caller identity, object/tenant checks, sensitive data, and mutations."}
            for index in range(worker_count)]
        for index, group_id in enumerate(group_ids):
            tasks[index % worker_count]["group_ids"].append(group_id)
        plan_source = "root_plan_error_fallback" if root_error else "validated_runtime_fallback"
    else:
        plan_source = "root_agent"
    # Bound each temporary worker's source payload even if Root assigns most
    # groups to one task. Root retains the assignment and focus; oversized
    # assignments become multiple runtime workers with the same focus.
    bounded_tasks = []
    max_worker_source_chars = 180000
    for task in tasks:
        group_ids_for_task = task.pop("group_ids", task.get("source_group_ids", []))
        chunks, current_ids, current_chars = [], [], 0
        for group_id in group_ids_for_task:
            group_chars = sum(len(unit["source"]) for unit in group_map[group_id])
            if current_ids and current_chars + group_chars > max_worker_source_chars:
                chunks.append(current_ids)
                current_ids, current_chars = [], 0
            current_ids.append(group_id)
            current_chars += group_chars
        if current_ids:
            chunks.append(current_ids)
        for index, chunk_ids in enumerate(chunks, 1):
            chunk_name = task["name"] if len(chunks) == 1 else f"{task['name'][:36]}_part{index}"
            bounded_tasks.append({"name": chunk_name, "focus": task["focus"],
                "source_group_ids": chunk_ids,
                "unit_ids": [unit["id"] for group_id in chunk_ids
                             for unit in group_map[group_id]]})
    tasks = bounded_tasks
    unit_map = {item["id"]: item for item in units}

    endpoint_item = obj({
        "endpoint_id": {"type": "string", "maxLength": 100},
        "method": {"type": "string", "maxLength": 12},
        "path": {"type": "string", "maxLength": 240},
        "handler": {"type": "string", "maxLength": 100},
        "action": {"type": "string", "enum": ["read", "create", "update", "delete", "workflow", "unknown"]},
        "object_type": {"type": "string", "maxLength": 80},
        "identifier_fields": arr({"type": "string", "maxLength": 60}, 8),
        "owner_or_tenant_fields": arr({"type": "string", "maxLength": 80}, 10),
        "sensitive_fields": arr({"type": "string", "maxLength": 80}, 12),
        "authn": {"type": "string", "maxLength": 100},
        "authorization_rule": {"type": "string", "maxLength": 220},
        "static_assessment": {"type": "string", "enum": ["candidate", "no_finding", "manual_review"]},
        "reason": {"type": "string", "maxLength": 220},
        "evidence": arr(obj({"file": {"type": "string", "enum": sorted(sources)},
                              "line": {"type": "integer"},
                              "quote": {"type": "string", "maxLength": 160}}), 3),
    })
    worker_schema = obj({"endpoints": arr(endpoint_item, 45),
        "shared_authorization_facts": arr(obj({"summary": {"type": "string", "maxLength": 180},
            "evidence": arr(obj({"file": {"type": "string", "enum": sorted(sources)},
                "line": {"type": "integer"}, "quote": {"type": "string", "maxLength": 160}}), 2)}), 12)})
    receipts, endpoints, shared = [], [], []
    for task in tasks:
        selected = [unit_map[uid] for uid in task["unit_ids"] if uid in unit_map]
        prompt = {"assignment": task,
            "business_context": planning_context(business_model or {}, limit=24,
                                                 sources=business_sources),
            "source_units": [{"id": unit["id"], "file": unit["file"], "code": unit["source"]}
                             for unit in selected]}
        try:
            result = model.ask("temporary_source_worker:" + task["name"],
                "You are a temporary source-analysis worker. Inspect only executable application source in your assignment. "
                "Extract concrete HTTP/RPC routes and authorization boundaries. Trace from request identity to the object "
                "lookup, authorization predicate, sensitive read or mutation, and response. Login alone is not object-level "
                "authorization. For each route report an evidence-backed static assessment and exact source citations. "
                "Do not infer runtime exploitability from a route name, comments, tests, or documentation. Do not output "
                "secrets. These are candidates for later HTTP verification, not confirmed findings.",
                prompt, worker_schema, 3000)
        except Exception as error:
            receipts.append({"task": task, "endpoint_count": 0, "shared_fact_count": 0,
                "source_worker_error": type(error).__name__, "endpoint_reviews": [], "shared_facts": []})
            continue
        clean_eps = []
        for endpoint in result.get("endpoints", []):
            endpoint["evidence"] = [proof for proof in endpoint.get("evidence", [])
                                     if _citation_valid(proof, sources)]
            if endpoint["evidence"]:
                clean_eps.append(endpoint)
        clean_shared = []
        for fact in result.get("shared_authorization_facts", []):
            fact["evidence"] = [proof for proof in fact.get("evidence", [])
                                 if _citation_valid(proof, sources)]
            if fact["evidence"]:
                clean_shared.append(fact)
        endpoints.extend(clean_eps)
        shared.extend(clean_shared)
        receipts.append({"task": task, "endpoint_count": len(clean_eps),
                         "shared_fact_count": len(clean_shared),
                         "endpoint_reviews": clean_eps, "shared_facts": clean_shared})
    # Stable ids plus exact Python decorator coverage prevent missed Flask/FastAPI routes.
    python_routes = _python_route_inventory(sources)
    api_spec_routes = _openapi_route_inventory(sources)
    parsed_routes = python_routes + api_spec_routes
    source_text = "\n".join(sources.values()).lower()
    enforce_api_spec_routes = bool(api_spec_routes and "connexion" in source_text)
    registered_method_paths = {(item["method"].upper(), item["path"]) for item in parsed_routes}
    parsed_by_signature = defaultdict(list)
    spec_by_method_path = defaultdict(list)
    spec_by_method_shape = defaultdict(list)
    for route in parsed_routes:
        parsed_by_signature[(route["method"].upper(), route["path"], route["handler"])].append(route)
    for route in api_spec_routes:
        spec_by_method_path[(route["method"].upper(), route["path"])].append(route)
        spec_by_method_shape[(route["method"].upper(), _route_shape(route["path"]))].append(route)
    deduped, seen = [], set()
    for endpoint in endpoints:
        endpoint["method"] = endpoint.get("method", "GET").upper()
        endpoint["handler"] = endpoint.get("handler", "").rsplit(".", 1)[-1]
        if enforce_api_spec_routes and (endpoint["method"], endpoint.get("path", "")) not in registered_method_paths:
            continue
        matches = parsed_by_signature.get((endpoint["method"], endpoint.get("path", ""),
                                           endpoint.get("handler", "")), [])
        if not matches and spec_by_method_path.get((endpoint["method"], endpoint.get("path", ""))):
            matches = spec_by_method_path[(endpoint["method"], endpoint.get("path", ""))]
            endpoint["handler"] = matches[0]["handler"]
        if not matches and spec_by_method_shape.get(
                (endpoint["method"], _route_shape(endpoint.get("path", "")))):
            matches = spec_by_method_shape[(endpoint["method"], _route_shape(endpoint.get("path", "")))]
            endpoint["path"] = matches[0]["path"]
            endpoint["handler"] = matches[0]["handler"]
        if any(proof["file"].endswith(".py") for proof in endpoint["evidence"]) and python_routes and not matches:
            continue
        route = matches[0] if matches else None
        source_file = route["file"] if route else (endpoint["evidence"][0]["file"] if endpoint["evidence"] else "source")
        key = (source_file, endpoint["method"], endpoint.get("path", ""), endpoint.get("handler", ""))
        if key in seen:
            continue
        seen.add(key)
        endpoint["endpoint_id"] = _stable_endpoint_id(source_file, endpoint["method"],
            endpoint.get("path", "route"), endpoint.get("handler", "handler"))
        if route:
            endpoint["heuristic_priority"] = route["heuristic_priority"]
            endpoint["heuristic_reason"] = route["heuristic_reason"]
            if route["heuristic_priority"] and endpoint.get("static_assessment") == "no_finding":
                endpoint["static_assessment"] = "manual_review"
                endpoint["reason"] = (endpoint.get("reason", "") + " " + route["heuristic_reason"]).strip()
        deduped.append(endpoint)
    model_signatures = {(item["method"], item.get("path", ""), item.get("handler", ""))
                        for item in deduped}
    supplemented = python_supplemented = api_spec_supplemented = 0
    python_signatures = {(item["method"], item["path"], item["handler"]) for item in python_routes}
    spec_signatures = {(item["method"], item["path"], item["handler"]) for item in api_spec_routes}
    for route in parsed_routes:
        signature = (route["method"], route["path"], route["handler"])
        if signature in model_signatures:
            continue
        deduped.append({"endpoint_id": _stable_endpoint_id(route["file"], route["method"],
                           route["path"], route["handler"]),
            "method": route["method"], "path": route["path"], "handler": route["handler"],
            "action": "unknown", "object_type": "unknown", "identifier_fields": [],
            "owner_or_tenant_fields": [], "sensitive_fields": [], "authn": "unknown",
            "authorization_rule": "not reviewed by source worker",
            "static_assessment": "manual_review",
            "reason": ("Deterministic route discovery found a route omitted by the source worker. "
                       + route["heuristic_reason"] if route["heuristic_reason"] else
                       "Deterministic route discovery found a route omitted by the source worker; review and test it."),
            "heuristic_priority": route["heuristic_priority"],
            "heuristic_reason": route["heuristic_reason"],
            "evidence": [{"file": route["file"], "line": route["line"], "quote": route["quote"]}]})
        model_signatures.add(signature)
        supplemented += 1
        if signature in python_signatures:
            python_supplemented += 1
        if signature in spec_signatures:
            api_spec_supplemented += 1
    return {"plan_source": plan_source, "worker_count": len(tasks),
            "source_unit_count": len(units), "python_decorator_route_count": len(python_routes),
            "api_spec_route_count": len(api_spec_routes),
            "python_routes_supplemented": python_supplemented,
            "api_spec_routes_supplemented": api_spec_supplemented,
            "routes_supplemented": supplemented, "source_root_error": root_error,
            "source_worker_error_count": sum("source_worker_error" in item for item in receipts),
            "endpoints": deduped,
            "shared_authorization_facts": shared, "worker_receipts": receipts,
            "business_model": business_model or {}}
