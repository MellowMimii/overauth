from __future__ import annotations

"""Root-planned dynamic test case generation from static boundaries."""

import concurrent.futures
import json
import re

from .business_model import planning_context
from .model import arr, obj
from .permissions import index_rows
from .sources import _path_parameter_segments, _request_matches_route, _request_uses_object_id, _route_object_compatible, _route_object_parameter, _route_parameters_configured
from .sources import PLACEHOLDER_RE
from .target import OBJECT_HIDDEN_FIELDS, OBJECT_META_FIELDS, OBJECT_SENSITIVE_FIELDS


def _request_schema(actors):
    return obj({"actor": {"type": "string", "enum": actors},
        "method": {"type": "string", "enum": ["GET", "POST", "PUT", "PATCH", "DELETE"]},
        "path": {"type": "string", "maxLength": 360},
        "query": obj({}, required=[], additional=True),
        "body": obj({}, required=[], additional=True),
        "content_type": {"type": "string", "enum": ["form", "json"]},
        "headers": obj({}, required=[], additional=True)})


def _deterministic_object_read_case(endpoint, objects, actors):
    """Create a narrowly scoped GET comparison for a configured object route."""
    if endpoint.get("method", "").upper() != "GET":
        return None
    path = endpoint.get("path", "")
    source_note = " ".join(str(endpoint.get(key, ""))
                           for key in ("path", "reason", "authorization_rule")).lower()
    if "mount point not in provided" in source_note or (
            "pure redirect" in source_note and "authorization deferred" in source_note):
        return None
    actor_names = [item.get("name") for item in actors]
    for alias, data in objects.items():
        owner = data.get("owner_actor")
        other = next((name for name in actor_names if name and name != owner), None)
        if not owner or owner not in actor_names or not other:
            continue
        binding = _route_object_parameter(endpoint, data, alias)
        if not binding:
            continue
        _, all_params = _path_parameter_segments(path)
        if len(all_params) != 1:
            continue
        object_param, _ = binding
        placeholder = "{{object:" + alias + ".id}}"
        parameter_pattern = re.compile(
            r"\{" + re.escape(object_param) + r"\}|<" + re.escape(object_param)
            + r">|:" + re.escape(object_param) + r"(?=/|$)")
        concrete_path, replacements = parameter_pattern.subn(placeholder, path, count=1)
        if replacements != 1:
            continue
        request = {"method": "GET", "path": concrete_path, "query": {}, "body": {},
                   "content_type": "json", "headers": {}}
        return {"case_id": "root_fallback_" + re.sub(r"[^A-Za-z0-9]", "", endpoint.get("endpoint_id", "route"))[-24:],
            "endpoint_id": endpoint["endpoint_id"], "route_key": f"{endpoint['method']} {path}",
            "kind": "read", "object_alias": alias,
            "owner_actor": owner, "test_actor": other,
            "control_request": {**request, "actor": owner},
            "test_request": {**request, "actor": other},
            "rationale": "Root generated an owner-vs-other GET comparison from a source-discovered object route and configured object identifier."}
    return None


def plan_dynamic_tests(model, static, sources, config, max_workers, business_model=None,
                       business_sources=None):
    business_model = business_model or static.get("business_model", {})
    business_sources = business_sources if business_sources is not None else sources
    actor_names = [item["name"] for item in config.get("actors", [])]
    objects = config.get("objects", {})
    rules = index_rows(config.get("permission_expectations", []), "expected")
    template_gaps = _find_unfilled_values(config)
    if template_gaps:
        return {"status": "needs_test_config", "reason":
            "The starter configuration still contains unfilled values; no dynamic requests were planned.",
            "setup_gaps": template_gaps, "workers": [], "cases": []}
    if len(actor_names) < 2:
        gaps = []
        gaps.append("config.actors: provide at least two distinct test identities")
        return {"status": "needs_test_config", "reason":
            "At least two configured actors are required for cross-identity tests.",
            "setup_gaps": gaps, "workers": [], "cases": []}
    # Avoid asking Root to rank hundreds of generic manual-review routes that
    # have neither a concrete source finding nor a configured object anchor.
    # Those routes remain visible in the coverage ledger, while the dynamic
    # planning pool stays small enough for Root to return a usable assignment.
    candidates = [item for item in static["endpoints"]
                  if item.get("static_assessment") == "candidate"
                  or (item.get("static_assessment") == "manual_review"
                      and item.get("heuristic_priority", 0) > 0)]
    # A configured protected object is an operator-provided dynamic test anchor.
    # Keep its source-discovered read route in the Root's assignment pool even
    # when a source worker assessed that route as no_finding or omitted its
    # ownership boundary. Otherwise temporary workers can spend the whole run
    # on helper methods that are not executable HTTP routes.
    configured_object_routes = [endpoint for endpoint in static["endpoints"]
        if _deterministic_object_read_case(endpoint, config.get("objects", {}),
                                          config.get("actors", []))]
    candidate_ids = {endpoint["endpoint_id"] for endpoint in candidates}
    candidates.extend(endpoint for endpoint in configured_object_routes
                      if endpoint["endpoint_id"] not in candidate_ids)
    assessment_rank = {"candidate": 2, "manual_review": 1, "no_finding": 0}
    candidates.sort(key=lambda item: (assessment_rank.get(item.get("static_assessment"), 0),
                                     item.get("heuristic_priority", 0)), reverse=True)
    endpoint_ids = [item["endpoint_id"] for item in candidates]
    if not candidates:
        candidates = static["endpoints"][:min(20, len(static["endpoints"]))]
        endpoint_ids = [item["endpoint_id"] for item in candidates]
    if not endpoint_ids:
        return {"status": "no_routes", "workers": [], "cases": []}
    root_schema = obj({"workers": arr(obj({"name": {"type": "string", "maxLength": 48},
        "endpoint_ids": arr({"type": "string", "enum": endpoint_ids}, 30),
        "goal": {"type": "string", "maxLength": 180}}), max_workers)})
    actor_meta = [{"name": actor["name"], "role": actor.get("role", "unspecified"),
                   "public_fields": sorted(actor.get("public_values", {}).keys())}
                  for actor in config.get("actors", [])]
    object_meta = [{"alias": alias, "type": data.get("type", "unknown"),
        "owner_actor": data.get("owner_actor", ""),
        "available_fields": sorted(k for k in data if k not in OBJECT_HIDDEN_FIELDS),
        "restorable_fields": sorted(data.get("original_values", {}))}
        for alias, data in objects.items()]
    root_error = None
    try:
        plan = model.ask("dynamic_root_plan",
            "You are the Root Agent planning dynamic authorization validation from the source-derived asset graph. "
            "Assign candidate routes to temporary test workers based on the supplied actor roles and object ownership map. "
            "Prioritize the largest test_priority and its rationale; test high-risk routes before easy safe baseline routes. "
            "Use evidence-linked Root review findings to focus coverage on source-backed semantic gaps, but treat them as "
            "questions to verify rather than vulnerability verdicts. Test object ownership boundaries when a protected object is involved. For function-level boundaries, "
            "compare an authorized role with a less-privileged role and do not invent object IDs, actor names, or routes.",
            {"endpoint_candidates": [{"endpoint_id": x["endpoint_id"], "method": x["method"],
                 "path": x["path"], "action": x["action"], "object_type": x["object_type"],
                 "authorization_rule": x["authorization_rule"], "reason": x["reason"],
                 "test_priority": x.get("heuristic_priority", 0),
                 "priority_rationale": x.get("heuristic_reason", "")} for x in candidates],
             "business_context": planning_context(business_model or {}, sources=business_sources),
             "actors": actor_meta, "objects": object_meta}, root_schema, 1700)
    except Exception as error:
        root_error = type(error).__name__
        plan = {"workers": []}
    tasks = plan.get("workers", [])
    assigned = [eid for task in tasks for eid in task.get("endpoint_ids", [])]
    if (not tasks or any(not task.get("endpoint_ids") for task in tasks)
            or any(eid not in endpoint_ids for eid in assigned)
            or len(assigned) != len(set(assigned))
            or any(not task.get("name", "").strip() for task in tasks)):
        # A runtime-derived temporary worker is created for each source candidate.
        fallback_candidates = [endpoint for endpoint in candidates
            if _deterministic_object_read_case(endpoint, objects, config.get("actors", []))]
        selected = fallback_candidates[:max_workers] or candidates[:max_workers]
        tasks = [{"name": f"{e['endpoint_id'][:30]}_test_worker",
                  "endpoint_ids": [e["endpoint_id"]],
                  "goal": "Build one owner-vs-other-actor HTTP test from this source boundary."}
                 for e in selected]
        plan_source = "root_agent_error_fallback" if root_error else "validated_runtime_endpoint_fallback"
    else:
        plan_source = "root_agent"
    # Keep Root in control, while ensuring the strongest source-derived gaps
    # cannot be displaced by a lower-risk route that is easier to test.
    assigned_ids = {eid for task in tasks for eid in task.get("endpoint_ids", [])}
    priority_ids = {item["endpoint_id"] for item in candidates
        if item.get("heuristic_priority", 0) >= 65 or item.get("static_assessment") == "candidate"}
    priority_ids.update(item["endpoint_id"] for item in configured_object_routes)
    priority_targets = [item for item in candidates if item["endpoint_id"] in priority_ids]
    for endpoint in priority_targets:
        endpoint_id = endpoint["endpoint_id"]
        if endpoint_id in assigned_ids:
            continue
        if len(tasks) < max_workers:
            tasks.append({"name": f"{endpoint_id[:28]}_followup_worker",
                          "endpoint_ids": [endpoint_id],
                          "goal": "Test the highest-priority source-derived authorization boundary."})
        elif tasks:
            recipient = min(tasks, key=lambda item: len(item.get("endpoint_ids", [])))
            if len(recipient.get("endpoint_ids", [])) < 30:
                recipient.setdefault("endpoint_ids", []).append(endpoint_id)
        assigned_ids.add(endpoint_id)
    endpoint_order = {item["endpoint_id"]: index for index, item in enumerate(candidates)}
    for task in tasks:
        task["endpoint_ids"] = sorted(task.get("endpoint_ids", []),
                                       key=lambda eid: endpoint_order.get(eid, len(endpoint_order)))
    req = _request_schema(actor_names)
    side_action_values = sorted({item.get("action") for item in config.get("permission_expectations", [])
        if item.get("expected") == "deny" and item.get("action")})
    side_effect_schema = arr(obj({
        "object_alias": {"type": "string", "enum": list(objects)},
        "request": req,
        "fields": arr({"type": "string", "maxLength": 80}, 8),
        "action": {"type": "string", "enum": side_action_values or [""]},
    }, required=["object_alias", "request", "fields", "action"]), 4)
    test_case = obj({
        "case_id": {"type": "string", "maxLength": 80},
        "endpoint_id": {"type": "string", "enum": endpoint_ids},
        "kind": {"type": "string", "enum": ["read", "write", "workflow"]},
        "object_alias": {"type": "string", "enum": [""] + list(objects)},
        "owner_actor": {"type": "string", "enum": actor_names},
        "test_actor": {"type": "string", "enum": actor_names},
        "control_request": req,
        "test_request": req,
        "verify_request": req,
        "cleanup_request": req,
        "side_effect_checks": side_effect_schema,
        "rationale": {"type": "string", "maxLength": 180},
    }, required=["case_id", "endpoint_id", "kind", "object_alias", "owner_actor",
                 "test_actor", "control_request", "test_request", "rationale"])
    worker_schema = obj({"cases": arr(test_case, 3)})
    endpoint_map = {item["endpoint_id"]: item for item in candidates}

    def has_configured_placeholders(request_spec, allow_verify=False):
        for location, value in (("path", request_spec.get("path", "")),
                                ("body", request_spec.get("body", {})),
                                ("query", request_spec.get("query", {}))):
            data = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
            for match in PLACEHOLDER_RE.finditer(data):
                kind, expression = match.group(1), match.group(2)
                if kind == "verify":
                    if (not allow_verify or location != "body"
                            or not all(expression.split("."))):
                        return False
                    continue
                if kind == "object":
                    alias, _, field = expression.partition(".")
                    if field.split(".", 1)[0] in OBJECT_META_FIELDS | OBJECT_SENSITIVE_FIELDS:
                        return False
                    current = objects.get(alias)
                    for part in field.split("."):
                        current = current.get(part) if isinstance(current, dict) else None
                    if current in (None, ""):
                        return False
                elif kind == "value":
                    alias, _, field = expression.partition(".")
                    current = config.get("values", {}).get(alias)
                    for part in field.split(".") if field else []:
                        current = current.get(part) if isinstance(current, dict) else None
                    if current in (None, ""):
                        return False
        return True

    def nested_value(value, path):
        for part in path:
            value = value.get(part) if isinstance(value, dict) else None
        return value

    def request_contains(request_spec, token):
        return (token in str(request_spec.get("path", ""))
                or token in json.dumps(request_spec.get("query", {}), ensure_ascii=False)
                or token in json.dumps(request_spec.get("body", {}), ensure_ascii=False))

    def matching_routes(request_spec, routes):
        return [route for route in routes if _request_matches_route(request_spec, route)
                and _route_parameters_configured(request_spec.get("path", ""), route.get("path", ""))]

    def plan_worker(task):
        scoped = [endpoint_map[eid] for eid in task["endpoint_ids"] if eid in endpoint_map]
        relevant = set(proof["file"] for endpoint in scoped for proof in endpoint["evidence"])
        snippets = {}
        for file_name in relevant:
            lines = sources[file_name].splitlines()
            ranges = []
            for endpoint in scoped:
                for proof in endpoint["evidence"]:
                    if proof["file"] == file_name and isinstance(proof.get("line"), int):
                        ranges.append((max(1, proof["line"] - 14),
                                       min(len(lines), proof["line"] + 48)))
            ranges.sort()
            merged = []
            for start_line, end_line in ranges:
                if merged and start_line <= merged[-1][1] + 1:
                    merged[-1] = (merged[-1][0], max(merged[-1][1], end_line))
                else:
                    merged.append((start_line, end_line))
            snippets[file_name] = [f"{number}: {lines[number-1]}"
                for start_line, end_line in merged
                for number in range(start_line, end_line + 1)][:300]
        worker_input = {"task": task,
            "endpoints": [{"endpoint_id": e["endpoint_id"], "method": e["method"],
                "path": e["path"], "handler": e["handler"], "action": e["action"],
                "object_type": e["object_type"], "identifier_fields": e["identifier_fields"],
                "owner_or_tenant_fields": e["owner_or_tenant_fields"],
                "sensitive_fields": e["sensitive_fields"],
                "route_marker_configured": bool(config.get("route_markers", {}).get(
                    f"{e['method']} {e['path']}", [])),
                "authorization_rule": e["authorization_rule"], "reason": e["reason"],
                "test_priority": e.get("heuristic_priority", 0),
                "priority_rationale": e.get("heuristic_reason", ""),
                "evidence": e["evidence"]} for e in scoped],
            "business_context_by_endpoint": {e["endpoint_id"]: planning_context(
                business_model or {}, e, limit=12, sources=business_sources) for e in scoped},
            "relevant_source": snippets,
            "actors": actor_meta, "objects": object_meta,
            "permission_expectations": [{"actor": item.get("actor"),
                "resource": item.get("resource"), "action": item.get("action"),
                "expected": item.get("expected"), "basis": item.get("basis")}
                for item in config.get("permission_expectations", [])],
            "placeholder_syntax": {"object_id": "{{object:alias.id}}",
                "object_field": "{{object:alias.field}}", "unique_write_probe": "{{probe:unique}}",
                "owner_verify_field_for_cleanup": "{{verify:field}}"},
            "csrf_config": {k: v for k, v in config.get("csrf", {}).items()
                            if k in {"form_field", "header"}},
            "mutation_policy": {"mutations_enabled": config.get("allow_mutations", False),
                "write_probe": "Every write test must place {{probe:unique}} in one changed field. control_request is an owner GET baseline, test_request is the only mutation, and verify_request is an owner GET read-back. "
                    "For PUT/PATCH restoration, restore every changed data field with its configured original_values placeholder; restore optimistic-lock/version fields with {{verify:field}}. For a created record, cleanup may DELETE only a route addressed by the unique probe, when explicitly enabled. "
                    "If source code derives, saves, or otherwise mutates a related object (such as a parent, ancestor, tenant, or linked record), add side_effect_checks for that exact configured object. Each check must use an owner GET, list observable fields named in the source hypothesis, and have a matching local permission expectation. These checks compare the related object's owner-read value before and after the test mutation, before cleanup."}}
        try:
            worker = model.ask("temporary_dynamic_test_worker:" + task["name"],
                "You are a temporary dynamic authorization test planner. Use the provided source analysis and evidence-linked "
                "business context to build exact "
                "HTTP tests. When assigned multiple boundaries, start with the highest test_priority. For object-scoped cases, "
                "compare a legitimate owner/control request with the same protected object requested or changed by another actor. "
                "For function-level cases, use an empty object_alias and compare an authorized actor with a less-privileged actor. "
                "Use relationships, tenant boundaries, delegated roles, sensitive fields, and lifecycle states to choose meaningful "
                "cross-identity scenarios. Preserve rule calculations, results, involved fields, exceptions, and original-source "
                "excerpts when choosing a test. Probe empty or boundary values only when they affect authorization or a protected "
                "state transition. Use Root review findings to choose unresolved boundary cases; they are test hypotheses, "
                "not findings. Treat source_behavior as current implementation evidence and documented_intent as "
                "stated policy; neither is a dynamic verdict. Do not turn model_inference or unknown into an asserted permission. "
                "Use configured actor names and object aliases only. Place object "
                "IDs in paths/bodies using {{object:alias.field}}; runtime credentials and real IDs stay inside the local "
                "executor. For reads, control_request and test_request must target the same object and use the same query and body. "
                "For writes/workflows, control_request must be a non-mutating owner GET baseline; test_request is the only "
                "mutation and must contain {{probe:unique}} in a changed field; verify_request must be an owner GET "
                "read-back. For a PUT/PATCH cleanup, restore every changed data field using "
                "{{object:alias.original_values.field}}. If source shows a related/ancestor object may be mutated, add side_effect_checks with the related object's owner GET and exact affected fields; select fields backed by a local deny expectation. Side-effect reads run before the test, after the test, and after cleanup. If cleanup needs an optimistic-lock/version field, use "
                "{{verify:field}} from the owner read-back in the cleanup body. For a created record, cleanup may DELETE only by the unique "
                "probe path when explicitly enabled. Do not "
                "test health or administrative routes unless they are in the source-derived authorization scope. Do not use a success status alone as proof.",
                worker_input, worker_schema, 2600)
        except Exception as error:
            fallback_cases = [case for endpoint in scoped
                if (case := _deterministic_object_read_case(endpoint, objects, config.get("actors", [])))]
            return fallback_cases, {"task": task, "planned_case_count": len(fallback_cases),
                "plan_source": "deterministic_object_route_fallback",
                "model_error": type(error).__name__, "cases": fallback_cases}
        accepted, rejected = [], []
        scoped_ids = {endpoint["endpoint_id"] for endpoint in scoped}
        for case in worker.get("cases", []):
            endpoint_id = case.get("endpoint_id")
            alias = case.get("object_alias", "")
            endpoint = endpoint_map.get(endpoint_id)
            if (endpoint_id not in scoped_ids
                    or case.get("owner_actor") == case.get("test_actor")
                    or (alias and alias not in objects)
                    or case.get("control_request", {}).get("actor") != case.get("owner_actor")
                    or case.get("test_request", {}).get("actor") != case.get("test_actor")):
                rejected.append({"endpoint_id": endpoint_id if endpoint_id in scoped_ids else None,
                    "reason": "invalid_assignment_or_test_context"})
                continue
            control_request, test_request = case["control_request"], case["test_request"]
            kind = case.get("kind")
            if alias:
                configured_owner = objects[alias].get("owner_actor")
                alias_token = "{{object:" + alias + "."
                if not configured_owner or case["owner_actor"] != configured_owner:
                    rejected.append({"endpoint_id": endpoint_id, "reason": "owner_actor_mismatch"})
                    continue
                if (not request_contains(test_request, alias_token)
                        or (kind == "read" and not request_contains(control_request, alias_token))
                        or (kind in {"write", "workflow"}
                            and not (request_contains(control_request, alias_token)
                                     or request_contains(control_request, "{{probe:unique}}")))):
                    rejected.append({"endpoint_id": endpoint_id, "reason": "missing_object_reference"})
                    continue
                if not _route_object_compatible(endpoint, objects[alias], alias):
                    rejected.append({"endpoint_id": endpoint_id, "reason": "object_type_mismatch"})
                    continue
                if (not _request_uses_object_id(endpoint, test_request, objects[alias], alias)
                        or (kind == "read" and not _request_uses_object_id(
                            endpoint, control_request, objects[alias], alias))):
                    rejected.append({"endpoint_id": endpoint_id, "reason": "object_id_not_bound_to_route"})
                    continue
            if (not _request_matches_route(test_request, endpoint)
                    or not _route_parameters_configured(test_request.get("path", ""), endpoint.get("path", ""))):
                rejected.append({"endpoint_id": endpoint_id, "reason": "request_outside_assigned_endpoint"})
                continue
            control_routes = matching_routes(control_request, static["endpoints"])
            if kind == "read" and (not _request_matches_route(control_request, endpoint)
                    or not _route_parameters_configured(control_request.get("path", ""), endpoint.get("path", ""))
                    or control_request.get("query", {}) != test_request.get("query", {})
                    or control_request.get("body", {}) != test_request.get("body", {})):
                rejected.append({"endpoint_id": endpoint_id, "reason": "read_comparison_mismatch"})
                continue
            if kind in {"write", "workflow"} and (
                    control_request.get("method", "").upper() != "GET" or not control_routes
                    or (not alias and not request_contains(control_request, "{{probe:unique}}"))
                    or (alias and request_contains(control_request, "{{object:" + alias + ".")
                        and not any(_route_object_compatible(route, objects[alias], alias)
                                    for route in control_routes))):
                rejected.append({"endpoint_id": endpoint_id, "reason": "invalid_owner_baseline_request"})
                continue
            if kind in {"write", "workflow"} and not config.get("allow_mutations", False):
                rejected.append({"endpoint_id": endpoint_id, "reason": "mutations_disabled"})
                continue
            if case.get("kind") not in {"read", "write", "workflow"}:
                rejected.append({"endpoint_id": endpoint_id, "reason": "unsupported_case_kind"})
                continue
            if (not has_configured_placeholders(control_request)
                    or not has_configured_placeholders(test_request)):
                rejected.append({"endpoint_id": endpoint_id, "reason": "unconfigured_placeholder"})
                continue
            if case["kind"] in {"write", "workflow"}:
                probe_token = "{{probe:unique}}"
                if not request_contains(test_request, probe_token):
                    rejected.append({"endpoint_id": endpoint_id, "reason": "missing_unique_write_probe"})
                    continue
                verify_request = case.get("verify_request")
                verify_routes = matching_routes(verify_request or {}, static["endpoints"])
                if (not verify_request or verify_request.get("actor") != case["owner_actor"]
                        or verify_request.get("method", "").upper() != "GET" or not verify_routes
                        or (alias and not request_contains(verify_request, "{{object:" + alias + "."))
                        or (not alias and not request_contains(verify_request, "{{probe:unique}}"))
                        or not has_configured_placeholders(verify_request)
                        or (alias and not any(_route_object_compatible(route, objects[alias], alias)
                                             for route in verify_routes))):
                    rejected.append({"endpoint_id": endpoint_id, "reason": "invalid_owner_verification_request"})
                    continue
            side_effect_checks = case.get("side_effect_checks", [])
            side_effect_invalid = False
            if side_effect_checks and kind not in {"write", "workflow"}:
                rejected.append({"endpoint_id": endpoint_id, "reason": "side_effect_check_requires_mutation"})
                continue
            for side_check in side_effect_checks:
                side_alias = side_check.get("object_alias", "")
                side_request = side_check.get("request", {})
                side_object = objects.get(side_alias, {})
                side_routes = matching_routes(side_request, static["endpoints"])
                fields = side_check.get("fields", [])
                valid_fields = (bool(fields) and len(fields) <= 8
                    and all(isinstance(field, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]{0,79}", field)
                            and field.split(".", 1)[0] not in OBJECT_META_FIELDS | OBJECT_SENSITIVE_FIELDS
                            for field in fields)
                    and len(fields) == len(set(fields)))
                valid_route = any(route.get("method", "").upper() == "GET"
                    and _request_uses_object_id(route, side_request, side_object, side_alias)
                    for route in side_routes)
                valid_policy = all(
                    (rule := rules.get((case.get("test_actor"), side_alias, side_check.get("action"))))
                    and rule.get("expected") == "deny" for field in fields)
                if (not side_alias or side_alias == alias or side_alias not in objects
                        or side_request.get("actor") != case.get("owner_actor")
                        or side_request.get("method", "").upper() != "GET"
                        or not valid_route or not valid_fields or not valid_policy
                        or not has_configured_placeholders(side_request)):
                    side_effect_invalid = True
                    break
            if side_effect_invalid:
                rejected.append({"endpoint_id": endpoint_id, "reason": "invalid_side_effect_check"})
                continue
            cleanup_request = case.get("cleanup_request")
            if cleanup_request:
                cleanup_routes = matching_routes(cleanup_request, static["endpoints"])
                cleanup_method = cleanup_request.get("method", "").upper()
                probe_token = "{{probe:unique}}"
                cleanup_valid = (kind in {"write", "workflow"}
                    and cleanup_request.get("actor") == case["owner_actor"]
                    and bool(cleanup_routes)
                    and has_configured_placeholders(cleanup_request, allow_verify=True))
                if cleanup_valid and test_request.get("method", "").upper() == "POST":
                    cleanup_valid = (cleanup_method == "DELETE"
                        and config.get("allow_cleanup_delete", False)
                        and probe_token in cleanup_request.get("path", ""))
                elif cleanup_valid and test_request.get("method", "").upper() in {"PUT", "PATCH"}:
                    def leaf_values(value, prefix=()):
                        if isinstance(value, dict):
                            return {path: leaf for key, child in value.items()
                                    for path, leaf in leaf_values(child, prefix + (str(key),)).items()}
                        if isinstance(value, list):
                            return {path: leaf for index, child in enumerate(value)
                                    for path, leaf in leaf_values(child, prefix + (str(index),)).items()}
                        return {prefix: value}
                    test_leaves = leaf_values(test_request.get("body", {}))
                    cleanup_leaves = leaf_values(cleanup_request.get("body", {}))
                    changed_probe_fields = {path for path, value in test_leaves.items()
                                            if isinstance(value, str) and probe_token in value}
                    concurrency_fields = {"lock_version", "lockVersion", "version", "revision", "etag"}
                    test_data_fields = {path for path in test_leaves
                                        if path and path[-1] not in concurrency_fields}
                    restored_data_fields = set()
                    verified_concurrency_fields = set()
                    for path, value in cleanup_leaves.items():
                        if not path or not isinstance(value, str):
                            continue
                        expected = "{{object:" + alias + ".original_values." + ".".join(path) + "}}"
                        if value == expected:
                            restored_data_fields.add(path)
                        elif (path[-1] in concurrency_fields
                              and re.fullmatch(r"\{\{verify:[A-Za-z0-9_.-]+\}\}", value)):
                            verified_concurrency_fields.add(path)
                    original_values = objects.get(alias, {}).get("original_values", {}) if alias else {}
                    cleanup_valid = (cleanup_method in {"PUT", "PATCH"} and bool(alias)
                        and cleanup_request.get("path") == test_request.get("path")
                        and set(cleanup_leaves) == restored_data_fields | verified_concurrency_fields
                        and test_data_fields == restored_data_fields
                        and changed_probe_fields <= test_data_fields
                        and bool(changed_probe_fields)
                        and (not verified_concurrency_fields or "verify_request" in case)
                        and all(nested_value(original_values, path) not in (None, "")
                                for path in test_data_fields))
                else:
                    cleanup_valid = False
                if not cleanup_valid:
                    rejected.append({"endpoint_id": endpoint_id, "reason": "invalid_cleanup_request"})
                    continue
            case["route_key"] = f"{endpoint['method']} {endpoint['path']}"
            accepted.append(case)
        if not accepted:
            fallback_cases = [case for endpoint in scoped
                if (case := _deterministic_object_read_case(endpoint, objects, config.get("actors", [])))]
            if fallback_cases:
                return fallback_cases, {"task": task, "planned_case_count": len(fallback_cases),
                    "plan_source": "deterministic_object_route_fallback",
                    "worker_returned_no_accepted_cases": True,
                    "worker_returned_no_cases": not bool(worker.get("cases")),
                    "cases": fallback_cases, "rejected_cases": rejected}
        return accepted, {"task": task, "planned_case_count": len(accepted), "cases": accepted,
            "rejected_cases": rejected}

    if tasks:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(max_workers, len(tasks))) as pool:
            planned = list(pool.map(plan_worker, tasks))
    else:
        planned = []
    all_cases = [case for cases_for_worker, _ in planned for case in cases_for_worker]
    receipts = [receipt for _, receipt in planned]
    # Fill safe object-read routes that workers omitted after a partial plan or
    # timeout. This makes route coverage independent of a worker's case count.
    planned_endpoint_ids = {case.get("endpoint_id") for case in all_cases}
    coverage_fallback_cases = []
    for endpoint in configured_object_routes:
        if endpoint["endpoint_id"] in planned_endpoint_ids:
            continue
        case = _deterministic_object_read_case(endpoint, objects, config.get("actors", []))
        if case:
            coverage_fallback_cases.append(case)
            planned_endpoint_ids.add(endpoint["endpoint_id"])
    all_cases.extend(coverage_fallback_cases)
    for case in all_cases:
        endpoint = endpoint_map.get(case.get("endpoint_id"), {})
        context = planning_context(business_model or {}, endpoint, limit=12,
                                   sources=business_sources)
        case["business_context_refs"] = {
            "concept_ids": [item["id"] for item in context["concepts"]],
            "rule_ids": [item["id"] for item in context["rules"]],
            "hypothesis_ids": [item["id"] for item in context["hypotheses_to_verify"]],
            "unknown_ids": [item["id"] for item in context["unknowns"]],
        }
    assigned_endpoint_ids = sorted({eid for task in tasks for eid in task.get("endpoint_ids", [])})
    unassigned_endpoint_ids = sorted(set(endpoint_ids) - set(assigned_endpoint_ids))
    return {"status": "planned", "plan_source": plan_source,
        "worker_count": len(tasks), "cases": all_cases, "worker_receipts": receipts,
        "coverage_fallback_cases": coverage_fallback_cases,
        "actor_names": actor_names, "object_aliases": sorted(objects),
        "assigned_endpoint_ids": assigned_endpoint_ids,
        "unassigned_endpoint_ids": unassigned_endpoint_ids}


def _find_unfilled_values(value, prefix="config"):
    gaps = []
    if isinstance(value, dict):
        for key, child in value.items():
            gaps.extend(_find_unfilled_values(child, f"{prefix}.{key}"))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            gaps.extend(_find_unfilled_values(child, f"{prefix}[{index}]"))
    elif isinstance(value, str) and re.match(r"^(?:REPLACE_WITH|OPTIONAL_)", value, re.I):
        gaps.append(prefix)
    return gaps
