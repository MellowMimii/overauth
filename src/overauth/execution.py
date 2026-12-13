from __future__ import annotations

"""Ordered case execution with local evidence grading."""

import json
import re
import time

from .permissions import assess, index_rows
from .sources import _request_matches_route, _request_uses_object_id, _route_parameters_configured
from .sources import PLACEHOLDER_RE
from .target import _login_response


def _body_text(response):
    return re.sub(r"\s+", " ", response["body"]).strip()


def _verification_payload(response):
    try:
        payload = json.loads(response.get("body", ""))
    except (TypeError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _verification_value(payload, path):
    current = payload
    for part in path.split("."):
        current = current.get(part) if isinstance(current, dict) else None
    if current is None or isinstance(current, (dict, list, bool)):
        return None
    return str(current)


def _object_version_placeholders(request_spec, alias):
    fields = set()
    version_names = {"lock_version", "lockVersion", "version", "revision"}
    body = json.dumps(request_spec.get("body", {}), ensure_ascii=False)
    for match in PLACEHOLDER_RE.finditer(body):
        if match.group(1) != "object":
            continue
        object_alias, _, field = match.group(2).partition(".")
        if object_alias == alias and field in version_names:
            fields.add(field)
    return fields


def _safe_execution_error(error):
    """Keep exception classes for triage without serializing local IDs or credentials."""
    detail = "request budget exhausted" if str(error) == "HTTP request budget exhausted" \
        else "details omitted to protect local test values"
    return f"{type(error).__name__}: {detail}"


def execute_cases(cases, config, target, max_requests):
    results = []
    rules = index_rows(config.get("permission_expectations", []), "expected")
    max_methods = {"read": {"GET"} | ({"POST"} if config.get("allow_post_reads", False) else set()),
                   "write": {"POST", "PUT", "PATCH"},
                   "workflow": {"POST", "PUT", "PATCH"}}
    objects = config.get("objects", {})
    for case in cases:
        event_start = len(target.log)
        alias = case.get("object_alias", "")
        obj_data = objects.get(alias, {})
        probe = "OVERAUTH_PROBE_" + str(int(time.time())) + "_" + case["case_id"][-6:]
        kind = case["kind"]
        if kind not in max_methods:
            results.append({"case_id": case["case_id"], "status": "rejected",
                "reason": f"unsupported case kind: {kind}"})
            continue
        attempt_method = case["test_request"].get("method", "GET").upper()
        if attempt_method not in max_methods[kind]:
            results.append({"case_id": case["case_id"], "status": "rejected",
                            "reason": f"method {attempt_method} is incompatible with {kind}"})
            continue
        if kind != "read" and not config.get("allow_mutations", False):
            results.append({"case_id": case["case_id"], "status": "skipped_mutation_disabled"})
            continue

        request_specs = [case.get("control_request", {}), case.get("test_request", {})]
        side_effect_checks = case.get("side_effect_checks", [])
        request_specs.extend(check.get("request", {}) for check in side_effect_checks)
        request_specs.extend(check.get("request", {}) for check in side_effect_checks)
        request_specs.extend(check.get("request", {}) for check in side_effect_checks)
        if kind != "read" and case.get("verify_request"):
            request_specs.append(case["verify_request"])
        if kind != "read" and case.get("cleanup_request"):
            request_specs.append(case["cleanup_request"])
        actors = {request.get("actor") for request in request_specs if request.get("actor")}
        login_preflight = 2 * sum(actor not in target.logged_in for actor in actors) \
            if config.get("login") else 0
        mutating_actors = {request.get("actor") for request in request_specs
            if request.get("actor") and request.get("method", "GET").upper() in {"POST", "PUT", "PATCH", "DELETE"}}
        csrf = config.get("csrf", {})
        csrf_preflight = sum(not target.csrf_tokens.get(actor) for actor in mutating_actors) \
            if csrf.get("discover_path") else 0
        required_requests = 2
        if kind != "read" and case.get("verify_request"):
            required_requests += 1
        if kind != "read" and case.get("cleanup_request"):
            required_requests += 1
        required_requests += 3 * len(side_effect_checks)
        if target.request_count + login_preflight + csrf_preflight + required_requests > min(
                max_requests, target.max_requests):
            results.append({"case_id": case["case_id"], "endpoint_id": case.get("endpoint_id"),
                "status": "skipped_request_budget_exhausted"})
            continue

        status, proof, cleanup, error_text = "inconclusive", {}, None, None
        observed = "unknown"
        mutation_may_have_happened = False
        verification_data = None
        side_effect_baselines = []
        side_effect_results = []
        side_effect_cleanup_results = []
        markers = list(dict.fromkeys(
            [str(x) for x in obj_data.get("markers", []) if x]
            + [str(x) for x in config.get("route_markers", {}).get(
                case.get("route_key", ""), []) if x]))
        try:
            control = target.execute(case["control_request"], probe, "owner_control")
            marker_control = [marker for marker in markers if marker in control["body"]]
            owner_control_object_bound = bool(alias and _request_uses_object_id(
                {"path": case.get("route_key", "").split(" ", 1)[-1]},
                case["control_request"], obj_data, alias))
            owner_control_valid = (200 <= control["status"] < 300
                                   and not _login_response(control, case["control_request"])
                                   and (kind != "read" or not markers or bool(marker_control)
                                        or owner_control_object_bound))
            baseline_reason = None
            if not owner_control_valid:
                baseline_reason = "invalid_owner_control"
            elif kind != "read" and probe in control["body"]:
                owner_control_valid = False
                baseline_reason = "write_probe_present_in_baseline"
            if baseline_reason:
                proof = {"control_status": control["status"], "test_status": None,
                    "configured_marker_in_control": bool(marker_control),
                    "owner_control_object_id_bound": owner_control_object_bound,
                    "owner_control_valid": False, "inconclusive_reason": baseline_reason}
            else:
                cleanup_request = case.get("cleanup_request")
                cleanup_verify_fields = (re.findall(
                    r"\{\{verify:([^{}]+)\}\}",
                    json.dumps(cleanup_request.get("body", {}), ensure_ascii=False))
                    if cleanup_request else [])
                control_payload = _verification_payload(control)
                test_version_fields = _object_version_placeholders(case["test_request"], alias)
                required_control_fields = set(cleanup_verify_fields) | test_version_fields
                if required_control_fields:
                    if (control_payload is None or any(
                            _verification_value(control_payload, field) is None
                            for field in required_control_fields)):
                        proof = {"control_status": control["status"], "test_status": None,
                            "owner_control_valid": True,
                            "inconclusive_reason": "version_unavailable_before_mutation"}
                        results.append({"case_id": case["case_id"],
                            "endpoint_id": case.get("endpoint_id"), "status": "inconclusive",
                            "permission": {"actor": case["test_request"].get("actor"),
                                "resource": alias, "action": case.get("route_key"),
                                **assess(rules.get((case["test_request"].get("actor"), alias,
                                                    case.get("route_key"))), "not_run")},
                            "kind": kind, "object_alias": alias, "proof": proof,
                            "cleanup": {"attempted": False, "reason": "mutation_not_started"},
                            "request_events": target.log[event_start:]})
                        continue
                # Refresh optimistic-lock values from the owner baseline before
                # each mutation. Earlier successful probes and cleanups can have
                # advanced the version on this same object.
                for field in test_version_fields:
                    obj_data[field] = control_payload[field]
                side_preflight_error = None
                for side_check in side_effect_checks:
                    side_alias = side_check.get("object_alias", "")
                    side_object = objects.get(side_alias, {})
                    side_request = side_check.get("request", {})
                    fields = side_check.get("fields", [])
                    if (not side_alias or side_alias == alias or not side_object
                            or side_request.get("actor") != case.get("owner_actor")
                            or side_request.get("method", "").upper() != "GET"
                            or not fields):
                        side_preflight_error = "invalid_side_effect_check"
                        break
                    side_route = next((route for route in (target.allowed_routes or [])
                        if route.get("method", "").upper() == "GET"
                        and _request_matches_route(side_request, route)
                        and _route_parameters_configured(side_request.get("path", ""), route.get("path", ""))), None)
                    if target.allowed_routes is not None and (not side_route or not _request_uses_object_id(
                            side_route, side_request, side_object, side_alias)):
                        side_preflight_error = "side_effect_object_not_bound_to_source_route"
                        break
                    if any((rules.get((case["test_request"].get("actor"), side_alias,
                                      side_check.get("action"))) or {}).get("expected") != "deny"
                           for field in fields):
                        side_preflight_error = "side_effect_deny_expectation_missing"
                        break
                    side_control = target.execute(side_request, probe, "side_effect_control")
                    side_payload = _verification_payload(side_control)
                    side_values = {field: _verification_value(side_payload, field) for field in fields}
                    if (not 200 <= side_control["status"] < 300
                            or _login_response(side_control, side_request)
                            or side_payload is None
                            or any(value is None for value in side_values.values())):
                        side_preflight_error = "invalid_side_effect_owner_control"
                        break
                    side_effect_baselines.append({"check": side_check, "values": side_values,
                        "control_status": side_control["status"]})
                if side_preflight_error:
                    proof = {"control_status": control["status"], "test_status": None,
                        "owner_control_valid": True, "inconclusive_reason": side_preflight_error}
                    results.append({"case_id": case["case_id"],
                        "endpoint_id": case.get("endpoint_id"), "status": "inconclusive",
                        "permission": {"actor": case["test_request"].get("actor"),
                            "resource": alias, "action": case.get("route_key"),
                            **assess(rules.get((case["test_request"].get("actor"), alias,
                                                case.get("route_key"))), "not_run")},
                        "kind": kind, "object_alias": alias, "proof": proof,
                        "side_effect_results": [],
                        "cleanup": {"attempted": False, "reason": "mutation_not_started"},
                        "request_events": target.log[event_start:]})
                    continue
                if kind != "read":
                    # Mark before dispatch: a timeout can happen after the server applied the change.
                    mutation_may_have_happened = True
                attempt = target.execute(case["test_request"], probe, "unauthorized_test")
                for baseline in side_effect_baselines:
                    side_check = baseline["check"]
                    side_request = side_check["request"]
                    side_alias = side_check["object_alias"]
                    side_verify = target.execute(side_request, probe, "side_effect_verify")
                    side_payload = _verification_payload(side_verify)
                    for field in side_check["fields"]:
                        value = _verification_value(side_payload, field)
                        changed = (value is not None
                            and value != baseline["values"].get(field))
                        side_observed = ("allowed" if changed else "denied") if (
                            200 <= side_verify["status"] < 300 and value is not None
                            and not _login_response(side_verify, side_request)) else "unknown"
                        side_action = side_check["action"]
                        side_permission = assess(rules.get((case["test_request"].get("actor"),
                            side_alias, side_action)), side_observed)
                        side_effect_results.append({"object_alias":side_alias,"field":field,
                            "action":side_action,"control_status":baseline["control_status"],
                            "verify_status":side_verify["status"],"changed":changed,
                            "observed":side_observed,"permission":side_permission,
                            "status":"confirmed_unauthorized_change" if side_permission.get("verdict")=="unexpected_access"
                                else "blocked_by_target" if side_permission.get("verdict")=="as_expected" and side_observed=="denied"
                                else "authorized_access" if side_permission.get("verdict")=="as_expected" and side_observed=="allowed"
                                else "inconclusive"})
                verify = None
                if case.get("verify_request") and kind != "read":
                    verify = target.execute(case["verify_request"], probe, "owner_verify")
                    verification_data = _verification_payload(verify)
                marker_attempt = [marker for marker in markers if marker in attempt["body"]]
                denied = attempt["status"] in (401, 403, 404) or _login_response(attempt, case["test_request"])
                if kind != "read" and denied:
                    # A completed authorization denial means the mutation was not accepted.
                    mutation_may_have_happened = False
                if kind == "read":
                    control_text, attempt_text = _body_text(control), _body_text(attempt)
                    confirmed = (200 <= attempt["status"] < 300
                                 and bool(set(marker_control) & set(marker_attempt)))
                    marker_scoped_denial = (200 <= attempt["status"] < 300
                        and not _login_response(attempt, case["test_request"])
                        and bool(marker_control) and not marker_attempt)
                    same_body = bool(control_text and attempt_text and control_text == attempt_text)
                    if confirmed:
                        observed = "allowed"
                    elif denied:
                        # A 404 is an intentional authorization response in many APIs.
                        # Here it is meaningful only after the same object passed the
                        # owner control request above; without that baseline it remains
                        # impossible to distinguish denial from a missing object.
                        observed = "denied" if attempt["status"] in (403, 404) else "unknown"
                    elif marker_scoped_denial:
                        # A collection may return 200 for other visible objects. If
                        # the owner sees the configured protected marker and the
                        # lower-privilege response does not, the protected object
                        # itself was not disclosed by this response.
                        observed = "denied"
                    elif 200 <= attempt["status"] < 300 and (
                            same_body or marker_control or not alias):
                        status = "candidate_requires_manual_review"
                    else:
                        status = "inconclusive"
                    proof = {"control_status": control["status"], "test_status": attempt["status"],
                             "configured_marker_in_control": bool(marker_control),
                             "configured_marker_in_test": bool(marker_attempt),
                             "protected_marker_absent_in_test": marker_scoped_denial,
                             "owner_control_object_id_bound": owner_control_object_bound,
                             "same_normalized_body": same_body}
                else:
                    changed = bool(verify and 200 <= verify["status"] < 300
                                   and probe in verify["body"] and probe not in control["body"])
                    confirmed = bool(200 <= attempt["status"] < 300 and changed)
                    if confirmed:
                        observed = "allowed"
                    elif denied:
                        # Once the owner has read this exact object successfully,
                        # a concealed 404 on the lower-privilege write is meaningful
                        # denial evidence just as it is for an object read.
                        observed = "denied" if attempt["status"] in (403, 404) and not changed else "unknown"
                    elif attempt["status"] < 400:
                        status = "candidate_requires_manual_review"
                    else:
                        status = "inconclusive"
                    proof = {"control_status": control["status"], "test_status": attempt["status"],
                             "verify_status": verify["status"] if verify else None,
                             "unique_probe_visible_after_test": changed}
                proof["owner_control_valid"] = owner_control_valid
        except Exception as error:
            status = "execution_error"
            error_text = _safe_execution_error(error)
        finally:
            if kind != "read" and mutation_may_have_happened:
                cleanup_request = case.get("cleanup_request")
                if cleanup_request:
                    try:
                        cleanup_result = target.execute(cleanup_request, probe, "cleanup",
                                                        verification=verification_data)
                        cleanup = {"attempted": True, "status": cleanup_result["status"],
                            "succeeded": 200 <= cleanup_result["status"] < 300}
                    except Exception as cleanup_error:
                        cleanup = {"attempted": True, "succeeded": False,
                            "error": _safe_execution_error(cleanup_error)}
                else:
                    cleanup = {"attempted": False, "operator_action_needed": True}
                for baseline in side_effect_baselines:
                    side_check = baseline["check"]
                    try:
                        side_response = target.execute(side_check["request"], probe,
                                                       "side_effect_cleanup_verify")
                    except Exception as side_cleanup_error:
                        side_effect_cleanup_results.append({"object_alias":side_check["object_alias"],
                            "succeeded":False,"error":_safe_execution_error(side_cleanup_error)})
                        continue
                    side_payload = _verification_payload(side_response)
                    restored_fields = {field: (_verification_value(side_payload, field)
                        == baseline["values"].get(field))
                        for field in side_check["fields"]}
                    side_restored = (200 <= side_response["status"] < 300
                        and not _login_response(side_response, side_check["request"])
                        and all(restored_fields.values()))
                    side_effect_cleanup_results.append({"object_alias":side_check["object_alias"],
                        "status":side_response["status"],"restored_fields":restored_fields,
                        "succeeded":side_restored})
                if side_effect_cleanup_results:
                    cleanup["side_effects_restored"] = all(
                        item["succeeded"] for item in side_effect_cleanup_results)
                    cleanup["succeeded"] = bool(cleanup.get("succeeded")) and cleanup["side_effects_restored"]
        actor = case["test_request"].get("actor")
        action = case.get("route_key")
        policy = assess(rules.get((actor, alias, action)), observed)
        side_effect_violation = any(item.get("permission", {}).get("verdict") == "unexpected_access"
                                    for item in side_effect_results)
        if side_effect_violation:
            status = "confirmed_unauthorized_change"
        elif policy["verdict"] == "unexpected_access":
            status = "confirmed_unauthorized_read" if kind == "read" else "confirmed_unauthorized_change"
        elif policy["verdict"] == "unexpected_denial":
            status = "unexpected_denial"
        elif policy["verdict"] == "as_expected":
            status = "authorized_access" if observed == "allowed" else "blocked_by_target"
        elif observed != "unknown":
            proof["inconclusive_reason"] = "permission_expectation_missing"
        if side_effect_results:
            proof["side_effects"] = [{"object_alias":item["object_alias"],"field":item["field"],
                "control_status":item["control_status"],"verify_status":item["verify_status"],
                "changed":item["changed"],"observed":item["observed"]}
                for item in side_effect_results]
        result = {"case_id": case["case_id"], "endpoint_id": case.get("endpoint_id"),
            "permission": {"actor": actor, "resource": alias, "action": action, **policy},
            "kind": kind, "object_alias": alias, "status": status, "proof": proof,
            "cleanup": cleanup, "side_effect_results":side_effect_results,
            "side_effect_cleanup_results":side_effect_cleanup_results,
            "request_events": target.log[event_start:]}
        if error_text:
            result["error"] = error_text
        if "rationale" in case:
            result["rationale"] = case["rationale"]
        results.append(result)
    for case, result in zip(cases, results):
        if "permission" not in result:
            result.setdefault("endpoint_id", case.get("endpoint_id"))
            actor = case["test_request"].get("actor")
            alias = case.get("object_alias", "")
            action = case.get("route_key")
            result["permission"] = {"actor": actor, "resource": alias, "action": action,
                **assess(rules.get((actor, alias, action)), "not_run")}
    return results
