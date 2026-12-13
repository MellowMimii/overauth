from __future__ import annotations

"""End-to-end audit orchestration.

The engine wires the staged pipeline: source loading, business-model
extraction, static analysis, dynamic planning, local execution, and
reconciliation. Each stage lives in its own module; the imports below
re-export the previous flat ``overauth.engine`` surface so existing
callers keep working.
"""

import json
import os
import shutil
import time
from pathlib import Path

from .business_model import extract_business_model, planning_context
from .execution import execute_cases
from .model import Model, arr, obj
from .permissions import index_rows
from .planning import plan_dynamic_tests
from .reconcile import _evidence_bound_reconciliation, root_reconcile
from .reporting import build_coverage_ledger, build_review_queue
from .sources import load_business_documents, load_sources, make_units
from .static_analysis import static_analysis
from .target import HttpTarget

__all__ = [
    "Model", "HttpTarget", "execute_cases", "root_reconcile",
    "static_analysis", "plan_dynamic_tests", "extract_business_model",
    "planning_context", "load_sources", "load_business_documents",
    "make_units", "obj", "arr", "run",
]


def _load_config(path):
    config = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
    if not isinstance(config, dict):
        raise ValueError("test configuration must be a JSON object")
    if "snapshot" in config and not (isinstance(config["snapshot"], str) and config["snapshot"].strip()):
        raise ValueError("config.snapshot must be a non-empty fixture identifier")
    actors = config.get("actors", [])
    objects = config.get("objects", {})
    if not isinstance(actors, list) or any(not isinstance(actor, dict) for actor in actors):
        raise ValueError("config.actors must be a list of actor objects")
    names = [actor.get("name") for actor in actors]
    if any(not isinstance(name, str) or not name.strip() for name in names):
        raise ValueError("every configured actor needs a non-empty name")
    if len(names) != len(set(names)):
        raise ValueError("configured actor names must be unique")
    if not isinstance(objects, dict) or any(not isinstance(value, dict) for value in objects.values()):
        raise ValueError("config.objects must map aliases to object objects")
    for actor, resource, _ in index_rows(config.get("permission_expectations", []), "expected"):
        if actor not in names or (resource and resource not in objects):
            raise ValueError("permission_expectations must reference configured actors and resource aliases")
    excluded = config.get("excluded_path_prefixes", [])
    if not isinstance(excluded, list) or any(not isinstance(item, str)
            or not item.startswith("/") or item.startswith("//") or "\\" in item for item in excluded):
        raise ValueError("config.excluded_path_prefixes must contain same-origin absolute paths")
    if not isinstance(config.get("allow_mutations", False), bool):
        raise ValueError("config.allow_mutations must be true or false")
    if not isinstance(config.get("allow_cleanup_delete", False), bool):
        raise ValueError("config.allow_cleanup_delete must be true or false")
    if not isinstance(config.get("allow_post_reads", False), bool):
        raise ValueError("config.allow_post_reads must be true or false")
    route_markers = config.get("route_markers", {})
    if not isinstance(route_markers, dict) or any(
            not isinstance(key, str) or not isinstance(markers, list)
            or any(not isinstance(marker, str) for marker in markers)
            for key, markers in route_markers.items()):
        raise ValueError("config.route_markers must map route keys to lists of marker strings")
    for actor in actors:
        if not isinstance(actor.get("headers", {}), dict):
            raise ValueError(f"headers for actor {actor['name']} must be an object")
        if not isinstance(actor.get("public_values", {}), dict):
            raise ValueError(f"public_values for actor {actor['name']} must be an object")
    for alias, data in objects.items():
        if not isinstance(alias, str) or not alias:
            raise ValueError("config.objects aliases must be non-empty strings")
        if not isinstance(data.get("markers", []), list) or any(
                not isinstance(marker, str) for marker in data.get("markers", [])):
            raise ValueError(f"markers for object {alias} must be a list of strings")
        if not isinstance(data.get("original_values", {}), dict):
            raise ValueError(f"original_values for object {alias} must be an object")
        owner = data.get("owner_actor")
        if owner is not None and (not isinstance(owner, str) or owner not in names):
            raise ValueError(f"owner_actor for object {alias} must name a configured actor")
    if not isinstance(config.get("values", {}), dict):
        raise ValueError("config.values must be an object")
    login = config.get("login")
    if login is not None:
        if not isinstance(login, dict) or not isinstance(login.get("fields", {}), dict):
            raise ValueError("config.login must be an object with a fields object")
        login_path = login.get("path", "/login")
        if (not isinstance(login_path, str) or not login_path.startswith("/")
                or login_path.startswith("//") or "\\" in login_path):
            raise ValueError("config.login.path must be a same-origin absolute path")
        login_method = login.get("method", "POST")
        if not isinstance(login_method, str) or login_method.upper() not in {
                "GET", "POST", "PUT", "PATCH", "DELETE"}:
            raise ValueError("config.login.method is not an allowed HTTP method")
    csrf = config.get("csrf", {})
    if not isinstance(csrf, dict):
        raise ValueError("config.csrf must be an object")
    discover_path = csrf.get("discover_path")
    if discover_path is not None and (not isinstance(discover_path, str)
            or not discover_path.startswith("/") or discover_path.startswith("//") or "\\" in discover_path):
        raise ValueError("config.csrf.discover_path must be a same-origin absolute path")
    return config


def run(args):
    start = time.monotonic()
    config = _load_config(args.config)
    target = HttpTarget(args.target_url, config, args.allow_host,
                        config.get("excluded_path_prefixes", []),
                        max_requests=args.max_requests,
                        include_response_excerpts=args.include_response_excerpts)
    if args.backend in {"ollama", "openai_compatible"} and not args.model:
        raise ValueError(f"--model is required when --backend={args.backend}")
    if args.backend == "openai_compatible" and not os.environ.get(args.api_key_env):
        raise ValueError(f"Environment variable {args.api_key_env} is required for this backend")
    if args.backend == "claude_cli" and not (Path(args.claude_command).is_file()
            or shutil.which(args.claude_command)):
        raise ValueError(f"Claude CLI command not found: {args.claude_command}")
    source_root, sources, skipped = load_sources(args.source_root, args.include, args.exclude,
                                                args.redact, args.max_files)
    skip_business_model = getattr(args, "skip_business_model", False)
    if skip_business_model:
        business_docs, skipped_docs = {}, []
    else:
        business_docs, skipped_docs = load_business_documents(source_root, args.include, args.exclude,
            args.redact, max_files=min(args.max_files, 80))
    units = make_units(sources)
    business_units = units if skip_business_model else make_units(
        {**sources, **business_docs}, max_chars=7000)
    model = Model(args.backend, args.model, args.claude_command, args.ollama,
                  args.api_base_url, args.api_key_env, effort=args.claude_effort)
    if skip_business_model:
        business_model = {"status": "skipped_for_ablation", "summary": "Disabled for an ablation run.",
            "concepts": [], "rules": [], "unknowns": [], "conflicts": [], "worker_receipts": [],
            "root_plan_source": "not_run", "worker_count": 0,
            "grounded_rule_count": 0, "ungrounded_rule_count": 0,
            "root_review_summary": {"task_count": 0, "completed_task_count": 0,
                "partial_task_count": 0, "claim_count": 0, "reviewed_claim_count": 0,
                "needs_review_claim_count": 0, "unreviewed_claim_count": 0,
                "added_claim_count": 0}}
        print("[1/5] Business-model extraction skipped for ablation comparison.", flush=True)
    else:
        print("[1/5] Root is building a business authorization model from source and project docs...", flush=True)
        business_model = extract_business_model(model, business_units, sources, business_docs,
                                                args.max_workers)
    print(f"      grounded rules={business_model['grounded_rule_count']} "
          f"concepts={sum(x.get('evidence_status') == 'grounded' for x in business_model['concepts'])} "
          f"unknowns={len(business_model['unknowns'])} conflicts={len(business_model['conflicts'])}", flush=True)
    review = business_model.get("root_review_summary", {})
    print(f"      Root review: {review.get('completed_task_count', 0)}/"
          f"{review.get('task_count', 0)} tasks complete; "
          f"claims reviewed={review.get('reviewed_claim_count', 0)} "
          f"needs_review={review.get('needs_review_claim_count', 0)} "
          f"unreviewed={review.get('unreviewed_claim_count', 0)} "
          f"added={review.get('added_claim_count', 0)}", flush=True)
    print(f"[2/5] Root is assigning temporary workers across {len(sources)} source files...", flush=True)
    business_sources = {**sources, **business_docs}
    static = static_analysis(model, units, sources, args.max_workers, business_model,
                             business_sources) if units else {
        "source_unit_count": 0, "endpoints": [], "shared_authorization_facts": [],
        "worker_receipts": [], "python_decorator_route_count": 0,
        "api_spec_route_count": 0, "python_routes_supplemented": 0,
        "api_spec_routes_supplemented": 0, "routes_supplemented": 0,
        "source_root_error": "no_source_units", "source_worker_error_count": 0,
        "worker_count": 0, "plan_source": "not_run", "business_model": business_model}
    target.set_allowed_routes(static["endpoints"])
    print(f"      source units={static['source_unit_count']} routes={len(static['endpoints'])} "
          f"static candidates={sum(x['static_assessment']=='candidate' for x in static['endpoints'])}", flush=True)
    print("[3/5] Root is turning source boundaries and business context into temporary HTTP test workers...", flush=True)
    model.timeout = args.dynamic_timeout
    planning = plan_dynamic_tests(model, static, sources, config, args.max_workers,
                                  business_model, business_sources)
    executed = []
    if planning.get("cases"):
        print(f"[4/5] Executing {len(planning['cases'])} owner-vs-other-actor test cases...", flush=True)
        executed = execute_cases(planning["cases"], config, target, args.max_requests)
    else:
        print("[4/5] No executable cases were planned; report records the missing setup.", flush=True)
    print("[5/5] Root is reconciling source claims against HTTP request/response evidence...", flush=True)
    reconciliation_source = "root_agent"
    if static["endpoints"]:
        try:
            reconciled = root_reconcile(model, static, planning.get("cases", []), executed,
                                        max_workers=args.max_workers)
            if any("permission" in row for row in executed):
                reconciliation_source = "root_agent_with_local_permission_verdicts"
        except Exception as error:
            reconciliation_source = "evidence_bound_fallback"
            reconciled = _evidence_bound_reconciliation(static, executed)
            planning.setdefault("worker_receipts", []).append({
                "root_reconciliation_fallback": type(error).__name__})
    else:
        reconciled = []
    report = {"tool": "Overauth Source-First Multi-Agent", "mode": "source_guided_dynamic_authorization_audit",
        "snapshot": config.get("snapshot"),
        "target": target.base_url,
        "model": {"backend": args.backend,
                  "name": args.model or ("cli-default" if args.backend == "claude_cli" else None),
                  "effort": args.claude_effort if args.backend == "claude_cli" else None},
        "source_scope": {"root": str(source_root), "files_read": sorted(sources),
            "files_sent_to_model": sorted({unit["file"] for unit in units}
                | (set() if skip_business_model else {unit["file"] for unit in business_units})),
            "files_sent_to_source_analysis_model": sorted({unit["file"] for unit in units}),
            "business_documents_read": sorted(business_docs),
            "files_sent_to_business_model": [] if skip_business_model else
                sorted({unit["file"] for unit in business_units}),
            "business_documents_skipped": skipped_docs,
            "business_model_unit_count": 0 if skip_business_model else len(business_units),
            "api_spec_route_units_compacted": static["api_spec_route_count"],
            "excluded_by_filter": skipped, "line_citations_validated": True,
            "source_sent_to_model": True, "auth_config_sent_to_model": False},
        "asset_graph": {"routes": static["endpoints"],
            "shared_authorization_facts": static["shared_authorization_facts"],
            "worker_receipts": static["worker_receipts"],
            "python_decorator_route_count": static["python_decorator_route_count"],
            "python_routes_supplemented": static["python_routes_supplemented"],
            "api_spec_route_count": static["api_spec_route_count"],
            "api_spec_routes_supplemented": static["api_spec_routes_supplemented"],
            "routes_supplemented": static["routes_supplemented"],
            "source_root_error": static["source_root_error"],
            "source_worker_error_count": static["source_worker_error_count"],
            "source_worker_count": static["worker_count"], "source_plan_source": static["plan_source"]},
        "business_model": business_model,
        "exploration_graph": {"dynamic_plan_source": planning.get("plan_source"),
            "dynamic_setup_status": planning.get("status"),
            "dynamic_setup_gaps": planning.get("setup_gaps", []),
            "dynamic_worker_count": planning.get("worker_count", 0),
            "configured_actor_names": [a.get("name") for a in config.get("actors", [])],
            "object_aliases": sorted(config.get("objects", {})),
            "assigned_endpoint_ids": planning.get("assigned_endpoint_ids", []),
            "unassigned_endpoint_ids": planning.get("unassigned_endpoint_ids", []),
            "worker_receipts": planning.get("worker_receipts", []),
            "planned_cases": planning.get("cases", []), "executed_cases": executed},
        "coverage_ledger": build_coverage_ledger(static["endpoints"], planning, executed),
        "root_reconciliation": reconciled,
        "root_reconciliation_source": reconciliation_source,
        "summary": {"source_route_count": len(static["endpoints"]),
            "static_candidate_count": sum(x["static_assessment"] == "candidate" for x in static["endpoints"]),
            "business_model_status": business_model.get("status", "unknown"),
            "grounded_business_rule_count": business_model.get("grounded_rule_count", 0),
            "business_context_case_count": sum(bool(case.get("business_context_refs", {}).get("concept_ids")
                or case.get("business_context_refs", {}).get("rule_ids")
                or case.get("business_context_refs", {}).get("hypothesis_ids")
                or case.get("business_context_refs", {}).get("unknown_ids"))
                for case in planning.get("cases", [])),
            "business_context_rule_ref_count": sum(len(case.get("business_context_refs", {}).get("rule_ids", []))
                for case in planning.get("cases", [])),
            "planned_test_count": len(planning.get("cases", [])),
            "executed_test_count": sum(x.get("status") in {"confirmed_unauthorized_read",
                "confirmed_unauthorized_change", "blocked_by_target",
                "authorized_access", "unexpected_denial", "candidate_requires_manual_review",
                "inconclusive"} for x in executed),
            "dynamically_confirmed_count": sum(x.get("status", "").startswith("confirmed_") for x in executed),
            "manual_review_count": sum(x.get("status") == "candidate_requires_manual_review" for x in executed),
            "request_count": target.request_count},
        "request_evidence": target.log, "model_calls": model.calls,
        "wall_seconds": round(time.monotonic() - start, 2)}
    report["review_queue"] = build_review_queue(report)
    output = Path(args.output).expanduser().absolute()
    output.parent.mkdir(parents=True, exist_ok=True)
    from .storage import write_private_text
    write_private_text(output, json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                       overwrite=args.force)
    print(json.dumps({"report": str(output), **report["summary"],
        "reconciled_findings": len(reconciled), "wall_seconds": report["wall_seconds"]},
        ensure_ascii=False, indent=2))
    return report
