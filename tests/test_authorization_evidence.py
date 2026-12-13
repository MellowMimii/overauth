import json
import unittest
from unittest.mock import Mock

from overauth.engine import HttpTarget, execute_cases, root_reconcile
from overauth.reporting import build_coverage_ledger


class DenialEvidenceTests(unittest.TestCase):
    def run_case(self, control_status, test_status, *, control_body="expected document",
                 control_path="/documents", markers=("expected document",), kind="read",
                 expected="deny", test_body="access denied"):
        method = "GET" if kind == "read" else "PATCH"
        case = {"case_id": "document-access", "endpoint_id": "document", "kind": kind,
            "object_alias": "document", "rationale": "Review expected permissions",
            "route_key": f"{method} /documents",
            "control_request": {"actor":"owner", "method": "GET", "path": "/documents"},
            "test_request": {"actor":"reader", "method": method, "path": "/documents"}}
        target = Mock(log=[], request_count=0, max_requests=2)
        target.execute.side_effect = [
            {"status": control_status, "body": control_body, "final_path": control_path},
            {"status": test_status, "body": test_body, "final_path": "/documents"},
        ]
        config = {"objects": {"document": {"markers": markers}}, "allow_mutations": kind != "read"}
        if expected:
            config["permission_expectations"] = [{"actor":"reader", "resource":"document",
                "action": case["route_key"], "expected":expected, "basis":"Fixture sharing settings"}]
        result, = execute_cases([case], config, target, 2)
        return case, result

    def test_successful_owner_control_supports_blocked_verdict(self):
        _, result = self.run_case(200, 403)
        self.assertEqual(result["status"], "blocked_by_target")
        self.assertTrue(result["proof"]["owner_control_valid"])

    def test_same_successful_read_depends_on_sharing_policy(self):
        for expected, status in (("allow", "authorized_access"), ("deny", "confirmed_unauthorized_read"),
                                 (None, "inconclusive")):
            with self.subTest(expected=expected):
                _, result = self.run_case(200, 200, expected=expected, test_body="expected document")
                self.assertEqual(result["status"], status)
                self.assertEqual(result["permission"]["observed"], "allowed")

    def test_authentication_failure_is_not_proof_of_permission_denial(self):
        _, result = self.run_case(200, 401)
        self.assertEqual(result["permission"]["observed"], "unknown")
        self.assertEqual(result["status"], "inconclusive")

    def test_failed_owner_control_leaves_denial_inconclusive(self):
        for status in (401, 404):
            with self.subTest(status=status):
                _, result = self.run_case(status, status)
                self.assertEqual(result["status"], "inconclusive")
                self.assertFalse(result["proof"]["owner_control_valid"])
                self.assertEqual(result["proof"]["inconclusive_reason"], "invalid_owner_control")

    def test_login_page_and_missing_marker_are_invalid_owner_controls(self):
        for options in ({"control_path": "/login"}, {"control_body": "different document"}):
            with self.subTest(options=options):
                _, result = self.run_case(200, 403, **options)
                self.assertEqual(result["status"], "inconclusive")

    def test_owner_control_can_succeed_without_configured_markers(self):
        _, result = self.run_case(200, 403, markers=())
        self.assertEqual(result["status"], "blocked_by_target")

    def test_write_denial_also_requires_successful_owner_control(self):
        for control_status, test_status, expected in (
                (200, 403, "blocked_by_target"), (200, 404, "blocked_by_target"),
                (401, 403, "inconclusive")):
            with self.subTest(control_status=control_status, test_status=test_status):
                _, result = self.run_case(control_status, test_status, kind="write")
                self.assertEqual(result["status"], expected)

    def test_write_cleanup_uses_owner_readback_for_version_field(self):
        case = {"case_id": "rollback-versioned-update", "endpoint_id": "work-package",
            "kind": "write", "object_alias": "wp", "owner_actor": "owner",
            "test_actor": "owner", "route_key": "PATCH /work_packages/{id}",
            "control_request": {"actor": "owner", "method": "GET", "path": "/work_packages/1"},
            "test_request": {"actor": "owner", "method": "PATCH", "path": "/work_packages/1",
                "content_type": "json", "body": {"subject": "{{probe:unique}}"}},
            "verify_request": {"actor": "owner", "method": "GET", "path": "/work_packages/1"},
            "cleanup_request": {"actor": "owner", "method": "PATCH", "path": "/work_packages/1",
                "content_type": "json", "body": {"subject": "{{object:wp.original_values.subject}}",
                    "lockVersion": "{{verify:lockVersion}}"}}}
        target = Mock(log=[], request_count=0, max_requests=4)
        seen_probe = []
        def execute(request, probe, source, **kwargs):
            if source == "owner_control":
                return {"status": 200, "body": '{"subject":"original","lockVersion":1}'}
            if source == "owner_verify":
                seen_probe.append(probe)
                return {"status": 200, "body": json.dumps({"subject": probe, "lockVersion": 2})}
            return {"status": 200, "body": "{}"}
        target.execute.side_effect = execute
        config = {"allow_mutations": True, "objects": {"wp": {
            "original_values": {"subject": "original"}}},
            "permission_expectations": [{"actor": "owner", "resource": "wp",
                "action": case["route_key"], "expected": "allow", "basis": "Fixture owner policy"}]}
        result, = execute_cases([case], config, target, 4)
        self.assertEqual(result["status"], "authorized_access")
        self.assertEqual(result["cleanup"]["succeeded"], True)
        self.assertEqual(target.execute.call_args_list[-1].kwargs["verification"],
                         {"subject": seen_probe[0], "lockVersion": 2})

        resolver = HttpTarget("http://127.0.0.1", config, [], [], max_requests=1)
        self.assertEqual(resolver._resolve_value({"lockVersion": "{{verify:lockVersion}}"},
                         "", {"lockVersion": 2}), {"lockVersion": 2})

    def test_sequential_mutations_refresh_optimistic_lock_from_owner_baseline(self):
        cases = []
        for index in range(2):
            cases.append({"case_id": f"version-refresh-{index}", "endpoint_id": "work-package",
                "kind": "write", "object_alias": "wp", "owner_actor": "owner",
                "test_actor": "reader", "route_key": "PATCH /work_packages/{id}",
                "control_request": {"actor": "owner", "method": "GET", "path": "/work_packages/1"},
                "test_request": {"actor": "reader", "method": "PATCH", "path": "/work_packages/1",
                    "content_type": "json", "body": {"lockVersion": "{{object:wp.lockVersion}}",
                        "subject": "probe"}}})
        target = Mock(log=[], request_count=0, max_requests=4)
        owner_versions = iter((1, 4))
        seen_versions = []

        def execute(request, probe, source, **kwargs):
            if source == "owner_control":
                return {"status": 200, "body": json.dumps({"subject": "original",
                    "lockVersion": next(owner_versions)})}
            if source == "unauthorized_test":
                seen_versions.append(config["objects"]["wp"]["lockVersion"])
                return {"status": 403, "body": "forbidden"}
            raise AssertionError(f"unexpected request source: {source}")

        target.execute.side_effect = execute
        config = {"allow_mutations": True, "objects": {"wp": {"lockVersion": 0}},
            "permission_expectations": [{"actor": "reader", "resource": "wp",
                "action": "PATCH /work_packages/{id}", "expected": "deny",
                "basis": "Reader role lacks edit permission"}]}
        results = execute_cases(cases, config, target, 4)
        self.assertEqual(seen_versions, [1, 4])
        self.assertEqual([result["status"] for result in results],
                         ["blocked_by_target", "blocked_by_target"])

    def test_related_object_side_effect_is_confirmed_and_restored(self):
        child_path = "/api/v3/work_packages/{{object:child.id}}"
        parent_path = "/api/v3/work_packages/{{object:parent.id}}"
        case = {"case_id": "cross-project-derived-field", "endpoint_id": "wp-update",
            "kind": "write", "object_alias": "child", "owner_actor": "owner",
            "test_actor": "member", "route_key": "PATCH /api/v3/work_packages/{id}",
            "control_request": {"actor": "owner", "method": "GET", "path": child_path},
            "test_request": {"actor": "member", "method": "PATCH", "path": child_path,
                "content_type": "json", "body": {"lockVersion": "{{object:child.lockVersion}}",
                    "subject": "{{probe:unique}}", "estimatedTime": "PT2H"}},
            "verify_request": {"actor": "owner", "method": "GET", "path": child_path},
            "cleanup_request": {"actor": "owner", "method": "PATCH", "path": child_path,
                "content_type": "json", "body": {"subject": "{{object:child.original_values.subject}}",
                    "estimatedTime": "{{object:child.original_values.estimatedTime}}",
                    "remainingTime": "{{object:child.original_values.remainingTime}}",
                    "lockVersion": "{{verify:lockVersion}}"}},
            "side_effect_checks": [{"object_alias": "parent",
                "request": {"actor": "owner", "method": "GET", "path": parent_path},
                "fields": ["derivedEstimatedTime"],
                "action": "PATCH /api/v3/work_packages/{id}"}]}
        wp_route = {"method": "GET", "path": "/api/v3/work_packages/{id}"}
        patch_route = {"method": "PATCH", "path": "/api/v3/work_packages/{id}"}
        target = Mock(log=[], request_count=0, max_requests=7,
            allowed_routes=[wp_route, patch_route])

        def execute(request, probe, source, **kwargs):
            if source == "owner_control":
                return {"status": 200, "body": json.dumps({"subject": "child-original",
                    "estimatedTime": "PT1H", "lockVersion": 1})}
            if source == "side_effect_control":
                return {"status": 200, "body": '{"derivedEstimatedTime":"PT1H"}'}
            if source == "unauthorized_test":
                return {"status": 200, "body": "{}"}
            if source == "side_effect_verify":
                return {"status": 200, "body": '{"derivedEstimatedTime":"PT2H"}'}
            if source == "owner_verify":
                return {"status": 200, "body": json.dumps({"subject": probe, "lockVersion": 2})}
            if source == "cleanup":
                return {"status": 200, "body": "{}"}
            if source == "side_effect_cleanup_verify":
                return {"status": 200, "body": '{"derivedEstimatedTime":"PT1H"}'}
            raise AssertionError(f"unexpected request source: {source}")

        target.execute.side_effect = execute
        config = {"allow_mutations": True, "objects": {
            "child": {"id": 2, "type": "WorkPackage", "owner_actor": "owner",
                "lockVersion": 1, "original_values": {"subject": "child-original",
                    "estimatedTime": "PT1H", "remainingTime": "PT1H"}},
            "parent": {"id": 1, "type": "WorkPackage", "owner_actor": "owner",
                "original_values": {"derivedEstimatedTime": "PT1H"}}},
            "permission_expectations": [
                {"actor": "member", "resource": "child", "action": case["route_key"],
                    "expected": "allow", "basis": "Member can edit the child project."},
                {"actor": "member", "resource": "parent",
                    "action": "PATCH /api/v3/work_packages/{id}", "expected": "deny",
                    "basis": "Member is not a member of the parent's project."}]}
        result, = execute_cases([case], config, target, 7)
        self.assertEqual(result["status"], "confirmed_unauthorized_change")
        self.assertEqual(result["permission"]["verdict"], "as_expected")
        self.assertEqual(result["side_effect_results"][0]["permission"]["verdict"],
                         "unexpected_access")
        self.assertTrue(result["cleanup"]["succeeded"])
        self.assertTrue(result["cleanup"]["side_effects_restored"])

    def test_invalid_control_stays_inconclusive_in_report(self):
        case, result = self.run_case(401, 401)
        route = {"endpoint_id": "document", "path": "/documents", "method": "GET",
            "static_assessment": "manual_review", "reason": "Review expected permissions", "evidence": []}
        model = Mock()
        model.ask.return_value = {"findings": [{"endpoint_id": "document", "verdict": "blocked",
            "case_ids": [case["case_id"]]}]}

        finding, = root_reconcile(model, {"endpoints": [route]}, [case], [result])
        self.assertEqual(finding["verdict"], "inconclusive")
        ledger = build_coverage_ledger([route], {"status": "planned", "cases": [case]}, [result])
        self.assertEqual(ledger["case_status_counts"], {"inconclusive": 1})


class ReconcileBatchTests(unittest.TestCase):
    """root_reconcile splits endpoints into scoped batches with per-batch fallback."""

    @staticmethod
    def _rows(count, status="inconclusive"):
        routes = [{"endpoint_id": f"e{index:02d}", "path": f"/r/{index}", "method": "GET",
            "static_assessment": "candidate", "reason": "candidate boundary",
            "evidence": []} for index in range(count)]
        cases = [{"case_id": f"c{index:02d}", "endpoint_id": f"e{index:02d}", "kind": "read",
            "rationale": "owner read"} for index in range(count)]
        results = [{"case_id": f"c{index:02d}", "endpoint_id": f"e{index:02d}",
            "status": status} for index in range(count)]
        return routes, cases, results

    def test_endpoints_are_reconciled_in_scoped_batches(self):
        routes, cases, results = self._rows(15)

        class Model:
            def __init__(self):
                self.calls = []

            def ask(self, name, system, user, schema, max_tokens):
                self.calls.append((name, user))
                return {"findings": [{"endpoint_id": route["endpoint_id"],
                    "verdict": "inconclusive", "summary": "kept",
                    "case_ids": [user["executed_results"][0]["case_id"]],
                    "evidence_basis": "receipt"} for route in user["static_routes"]]}

        model = Model()
        findings = root_reconcile(model, {"endpoints": routes}, cases, results,
                                  max_workers=2, batch_size=10)
        self.assertEqual(len(model.calls), 2)
        self.assertEqual([len(call[1]["static_routes"]) for call in model.calls], [10, 5])
        for name, user in model.calls:
            batch_endpoints = {route["endpoint_id"] for route in user["static_routes"]}
            self.assertTrue({row["endpoint_id"]
                             for row in user["executed_results"]} <= batch_endpoints)
            self.assertTrue({case["endpoint_id"]
                             for case in user["planned_cases"]} <= batch_endpoints)
        self.assertEqual(len(findings), 15)
        self.assertEqual({finding["verdict"] for finding in findings}, {"inconclusive"})

    def test_failed_batch_keeps_executor_proven_outcomes_only_for_itself(self):
        routes, cases, results = self._rows(12)
        results[0]["status"] = "confirmed_unauthorized_read"

        class Model:
            def ask(self, name, system, user, schema, max_tokens):
                if name.endswith("batch_00"):
                    raise RuntimeError("service unavailable")
                return {"findings": [{"endpoint_id": route["endpoint_id"],
                    "verdict": "candidate", "summary": "kept",
                    "case_ids": [], "evidence_basis": "static only"}
                    for route in user["static_routes"]]}

        findings = root_reconcile(Model(), {"endpoints": routes}, cases, results,
                                  max_workers=2, batch_size=10)
        by_endpoint = {finding["endpoint_id"]: finding for finding in findings}
        self.assertEqual(by_endpoint["e00"]["verdict"], "dynamically_confirmed")
        self.assertIn("confirmed_unauthorized_read",
                      by_endpoint["e00"]["evidence_basis"])
        # The failed batch keeps its executor-proven outcomes only.
        self.assertEqual({by_endpoint[f"e{index:02d}"]["verdict"]
                          for index in range(1, 10)}, {"inconclusive"})
        # The healthy batch keeps its Root verdicts.
        self.assertEqual({by_endpoint[f"e{index:02d}"]["verdict"]
                          for index in (10, 11)}, {"candidate"})

    def test_endpoints_without_receipts_never_reach_the_model(self):
        routes, cases, _ = self._rows(4)

        class Model:
            def ask(self, *args):
                raise AssertionError("no model call expected")

        findings = root_reconcile(Model(), {"endpoints": routes}, cases, [])
        self.assertEqual(findings, [])

    def test_locally_graded_endpoints_stay_deterministic(self):
        routes, cases, results = self._rows(2)
        results[0]["permission"] = {"verdict": "as_expected", "observed": "denied",
            "expected": "deny"}
        results[0]["status"] = "blocked_by_target"
        # The second endpoint never executed, so nothing but the graded
        # endpoint can produce a finding and no batch call is needed.
        cases, results = cases[:1], results[:1]

        class Model:
            def ask(self, *args):
                raise AssertionError("graded endpoints must not reach the model")

        findings = root_reconcile(Model(), {"endpoints": routes}, cases, results)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["endpoint_id"], "e00")
        self.assertEqual(findings[0]["verdict"], "blocked")


if __name__ == "__main__":
    unittest.main()
