import json
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from overauth.cli import main
from overauth.reporting import build_coverage_ledger, build_review_queue


def route(endpoint_id, assessment="manual_review"):
    return {"endpoint_id": endpoint_id, "method": "GET", "path": f"/{endpoint_id}",
        "static_assessment": assessment}


def case(endpoint_id, case_id):
    return {"endpoint_id": endpoint_id, "case_id": case_id, "kind": "read"}


def report(routes, cases, receipts, **planning):
    return {"asset_graph": {"routes": routes}, "exploration_graph": {
        "planned_cases": cases, "executed_cases": receipts, **planning}}


class ReviewQueueTests(unittest.TestCase):
    def assert_references_exist(self, audit_report, item):
        for reference in item["source_refs"]:
            node = audit_report
            for part in reference.split("/")[1:]:
                node = node[int(part)] if isinstance(node, list) else node[part]
            self.assertIsNotNone(node)

    def test_legacy_invalid_control_is_listed_and_valid_block_is_excluded(self):
        sample = report([route("invalid"), route("blocked"), route("confirmed")],
            [case("invalid", "case-1"), case("blocked", "case-2"), case("confirmed", "case-3")], [
                {"case_id": "case-1", "status": "blocked_by_target", "proof": {"control_status": 401}},
                {"case_id": "case-2", "status": "blocked_by_target", "proof": {"control_status": 200}},
                {"case_id": "case-3", "status": "confirmed_unauthorized_read"},
            ])

        queue = build_review_queue(sample)
        self.assertEqual(queue["item_count"], 1)
        item, = queue["items"]
        self.assertEqual(item["case_id"], "case-1")
        self.assertEqual(item["status"], "inconclusive")
        self.assertEqual(item["recorded_status"], "blocked_by_target")
        self.assertEqual(item["reason_codes"], ["invalid_owner_control"])
        self.assertIn("/exploration_graph/executed_cases/0", item["source_refs"])
        self.assert_references_exist(sample, item)

    def test_queue_links_precise_planning_and_budget_reasons(self):
        routes = [route("unassigned"), route("filtered"), route("budget"), route("outside", "no_finding")]
        cases = [case("budget", "case-budget")]
        workers = [{"task": {"endpoint_ids": ["filtered", "budget"]}, "rejected_cases": [
            {"endpoint_id": "filtered", "reason": "object_type_mismatch"}]}]
        planning = {"assigned_endpoint_ids": ["filtered", "budget"],
            "unassigned_endpoint_ids": ["unassigned"], "worker_receipts": workers}
        sample = report(routes, cases, [], **planning)

        old_queue = build_review_queue(sample)
        self.assertEqual(old_queue["items"][0]["reason_codes"], ["not_run"])

        sample["coverage_ledger"] = build_coverage_ledger(routes, {**planning, "status": "planned", "cases": cases}, [])
        items = {item["endpoint_id"]: item for item in build_review_queue(sample)["items"]}
        self.assertEqual(set(items), {"unassigned", "filtered", "budget"})
        self.assertEqual(items["filtered"]["reason_codes"], ["object_type_mismatch"])
        self.assertIn("/exploration_graph/worker_receipts/0", items["filtered"]["source_refs"])
        self.assertEqual(items["budget"]["reason_codes"], ["request_budget_exhausted"])
        self.assertIn("/coverage_ledger/endpoints/2/cases/0", items["budget"]["source_refs"])
        for item in items.values():
            self.assert_references_exist(sample, item)

    def test_setup_and_empty_inventory_are_reported_once_each(self):
        sample = report([], [], [], dynamic_setup_status="needs_test_config", dynamic_setup_gaps=["config.actors"])
        queue = build_review_queue(sample)
        self.assertEqual(queue["scope_counts"], {"run": 2})
        self.assertEqual([item["status"] for item in queue["items"]], ["needs_test_config", "no_routes"])
        self.assertEqual(queue["items"][0]["setup_gaps"], ["config.actors"])
        for item in queue["items"]:
            self.assert_references_exist(sample, item)

    def test_ambiguous_receipt_is_not_treated_as_success(self):
        sample = report([route("document")], [case("document", "case")], [
            {"case_id": "case", "endpoint_id": "different", "status": "blocked_by_target"},
        ])
        item, = build_review_queue(sample)["items"]
        self.assertEqual(item["reason_codes"], ["ambiguous_receipt"])
        self.assert_references_exist(sample, item)

    def test_audit_report_and_offline_cli_have_the_same_queue(self):
        def plan_cases(_model, static, _sources, _config, _max_workers,
                       _business_model=None, _business_sources=None):
            endpoint_id = static["endpoints"][0]["endpoint_id"]
            actors = {"failed-control": "reader", "valid-block": "reader", "shared-access": "shared_reader"}
            cases = [{**case(endpoint_id, label), "object_alias": "sample", "rationale": "Check the result",
                "route_key": "GET /documents",
                "control_request": {"actor": "owner", "method": "GET", "path": "/documents"},
                "test_request": {"actor": actors[label], "method": "GET", "path": "/documents"}}
                for label in actors]
            return {"status": "planned", "cases": cases, "assigned_endpoint_ids": [endpoint_id]}

        def response(status, body="denied"):
            return {"status": status, "body": body, "final_path": "/documents"}

        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "app.py").write_text('@app.get("/documents")\ndef documents():\n    return {}\n', encoding="utf-8")
            config, output = root / "config.json", root / "report.json"
            config.write_text(json.dumps({"actors": [{"name": "owner"}, {"name": "reader"},
                {"name": "shared_reader"}],
                "objects": {"sample": {"markers": ["expected content"]}},
                "permission_expectations": [
                    {"actor": "reader", "resource": "sample", "action": "GET /documents",
                        "expected": "deny", "basis": "Private document fixture"},
                    {"actor": "shared_reader", "resource": "sample", "action": "GET /documents",
                        "expected": "allow", "basis": "Owner granted read access"}]}), encoding="utf-8")
            responses = [response(401), response(200, "expected content"), response(403),
                response(200, "expected content"), response(200, "expected content")]
            with patch("overauth.engine.Model") as model, patch("overauth.engine.plan_dynamic_tests", side_effect=plan_cases), \
                    patch("overauth.engine.HttpTarget.execute", side_effect=responses) as execute, redirect_stdout(StringIO()):
                model.return_value.calls = []
                model.return_value.ask.return_value = {}
                main(["audit", "--source-root", str(root), "--target-url", "http://127.0.0.1",
                    "--config", str(config), "--output", str(output)])
                self.assertEqual(execute.call_count, len(responses))

            audit_report = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(audit_report["summary"]["executed_test_count"], 3)
            self.assertEqual(audit_report["summary"]["dynamically_confirmed_count"], 0)
            receipt_by_id = {receipt["case_id"]: receipt
                for receipt in audit_report["exploration_graph"]["executed_cases"]}
            self.assertEqual(receipt_by_id["shared-access"]["status"], "authorized_access")
            self.assertEqual(receipt_by_id["shared-access"]["permission"]["verdict"], "as_expected")
            self.assertTrue(any(item["verdict"] == "authorized"
                for item in audit_report["root_reconciliation"]))
            item, = audit_report["review_queue"]["items"]
            self.assertEqual(item["case_id"], "failed-control")
            self.assertEqual(item["reason_codes"], ["invalid_owner_control"])
            self.assert_references_exist(audit_report, item)
            stream = StringIO()
            with redirect_stdout(stream):
                main(["review-queue", str(output)])
            offline = json.loads(stream.getvalue())
            self.assertEqual(offline.pop("source_report"), str(output))
            self.assertEqual(offline, audit_report["review_queue"])

    def test_offline_cli_queue_and_history_preserve_the_source_reports(self):
        first = report([route("document")], [case("document", "old-id")], [
            {"case_id": "old-id", "status": "blocked_by_target", "proof": {"control_status": 404}},
        ])
        second = report([route("document")], [case("document", "new-id")], [
            {"case_id": "new-id", "status": "blocked_by_target", "proof": {"owner_control_valid": True}},
        ])
        with TemporaryDirectory() as temp:
            old, new, output = [Path(temp) / name for name in ("old.json", "new.json", "queue.json")]
            old_text = json.dumps(first)
            old.write_text(old_text, encoding="utf-8")
            new.write_text(json.dumps(second), encoding="utf-8")
            main(["review-queue", str(old), "--output", str(output)])
            queue = json.loads(output.read_text(encoding="utf-8"))
            item, = queue["items"]
            self.assertEqual(item["reason_codes"], ["invalid_owner_control"])
            self.assertEqual(queue["source_report"], str(old.resolve()))
            self.assertEqual(old.read_text(encoding="utf-8"), old_text)

            stream = StringIO()
            with redirect_stdout(stream):
                main(["review-history", "--review-id", "document-review", "--attempt", str(old), item["case_id"],
                    "--attempt", str(new), "new-id"])
            first_attempt, second_attempt = json.loads(stream.getvalue())["attempts"]
            self.assertEqual(first_attempt["review_reason"], "invalid_owner_control")
            self.assertEqual(second_attempt["execution_status"], "blocked_by_target")
            self.assertNotIn("review_reason", second_attempt)


if __name__ == "__main__":
    unittest.main()
