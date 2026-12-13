import unittest

from overauth.engine import plan_dynamic_tests


def inventory(count=5):
    endpoints = []
    for index in range(count):
        endpoints.append({
            "endpoint_id": f"document-route-{index}",
            "method": "GET",
            "path": f"/api/documents/{{document_id}}/{index}",
            "handler": f"get_document_{index}",
            "action": "read",
            "object_type": "document",
            "identifier_fields": ["document_id"],
            "owner_or_tenant_fields": ["creator_id"],
            "sensitive_fields": ["content"],
            "authorization_rule": "owner may read",
            "static_assessment": "candidate",
            "reason": "Object read boundary",
            "heuristic_priority": 90,
            "heuristic_reason": "Object-level read",
            "evidence": [{"file": "app.py", "line": 1, "quote": "get document"}],
        })
    return {"endpoints": endpoints}


class EmptyCaseModel:
    def __init__(self, root_workers):
        self.root_workers = root_workers
        self.worker_calls = []

    def ask(self, name, *_args, **_kwargs):
        if name == "dynamic_root_plan":
            return {"workers": self.root_workers}
        self.worker_calls.append(name)
        return {"cases": []}


def test_config():
    return {
        "actors": [
            {"name": "owner", "role": "user"},
            {"name": "other_user", "role": "user"},
        ],
        "objects": {
            "document": {
                "id": "doc-123",
                "type": "document",
                "owner_actor": "owner",
                "markers": ["private document marker"],
            }
        },
    }


class DynamicWorkerPlanningTests(unittest.TestCase):
    def setUp(self):
        self.static = inventory()
        self.sources = {"app.py": "def get_document():\n    pass\n"}

    def test_five_workers_returning_no_cases_get_deterministic_read_cases(self):
        endpoint_ids = [endpoint["endpoint_id"] for endpoint in self.static["endpoints"]]
        workers = [
            {"name": f"worker-{index}", "endpoint_ids": [endpoint_id], "goal": "Test this boundary"}
            for index, endpoint_id in enumerate(endpoint_ids)
        ]
        model = EmptyCaseModel(workers)

        result = plan_dynamic_tests(model, self.static, self.sources, test_config(), 5)

        self.assertEqual(result["worker_count"], 5)
        self.assertEqual(len(model.worker_calls), 5)
        self.assertEqual(len(result["worker_receipts"]), 5)
        self.assertEqual(len(result["cases"]), 5)
        self.assertEqual({case["endpoint_id"] for case in result["cases"]}, set(endpoint_ids))
        self.assertEqual([receipt["planned_case_count"] for receipt in result["worker_receipts"]], [1] * 5)

    def test_empty_root_assignments_trigger_five_worker_fallback(self):
        endpoint_ids = [endpoint["endpoint_id"] for endpoint in self.static["endpoints"]]
        workers = [
            {"name": "worker-0", "endpoint_ids": endpoint_ids, "goal": "Test assigned routes"},
            *[
                {"name": f"worker-{index}", "endpoint_ids": [], "goal": "Test assigned routes"}
                for index in range(1, 5)
            ],
        ]
        model = EmptyCaseModel(workers)

        result = plan_dynamic_tests(model, self.static, self.sources, test_config(), 5)

        self.assertEqual(result["plan_source"], "validated_runtime_endpoint_fallback")
        self.assertEqual(result["worker_count"], 5)
        self.assertEqual(len(model.worker_calls), 5)
        self.assertEqual(len(result["worker_receipts"]), 5)
        self.assertEqual(len(result["cases"]), 5)
        self.assertEqual([len(receipt["task"]["endpoint_ids"]) for receipt in result["worker_receipts"]], [1] * 5)
        self.assertEqual([receipt["planned_case_count"] for receipt in result["worker_receipts"]], [1] * 5)

    def test_root_worker_versioned_patch_cleanup_plan_is_accepted(self):
        get_id, patch_id = "record-get", "record-patch"
        path = "/api/v1/records/{id}"
        common = {"path": path, "object_type": "record", "identifier_fields": ["id"],
            "owner_or_tenant_fields": ["owner_id"], "sensitive_fields": ["title"],
            "authorization_rule": "owner may access this record", "evidence": [
                {"file": "app.py", "line": 1, "quote": "record endpoint"}]}
        static = {"endpoints": [
            {**common, "endpoint_id": get_id, "method": "GET", "handler": "show_record",
                "action": "read", "static_assessment": "no_finding", "reason": "Owner read",
                "heuristic_priority": 10, "heuristic_reason": "Configured fixture read"},
            {**common, "endpoint_id": patch_id, "method": "PATCH", "handler": "update_record",
                "action": "update", "static_assessment": "candidate", "reason": "Missing owner check",
                "heuristic_priority": 90, "heuristic_reason": "Object update boundary"}]}
        case = {"case_id": "versioned-patch", "endpoint_id": patch_id, "kind": "write",
            "object_alias": "record", "owner_actor": "owner", "test_actor": "other_user",
            "rationale": "Versioned update and rollback", "control_request": {
                "actor": "owner", "method": "GET", "path": "/api/v1/records/{{object:record.id}}"},
            "test_request": {"actor": "other_user", "method": "PATCH",
                "path": "/api/v1/records/{{object:record.id}}", "content_type": "json",
                "body": {"title": "{{probe:unique}}", "lockVersion": "{{object:record.lockVersion}}"}},
            "verify_request": {"actor": "owner", "method": "GET",
                "path": "/api/v1/records/{{object:record.id}}"},
            "cleanup_request": {"actor": "owner", "method": "PATCH",
                "path": "/api/v1/records/{{object:record.id}}", "content_type": "json",
                "body": {"title": "{{object:record.original_values.title}}",
                    "lockVersion": "{{verify:lockVersion}}"}}}

        class VersionedPlanModel:
            def ask(self, name, *_args, **_kwargs):
                if name == "dynamic_root_plan":
                    return {"workers": [
                        {"name": "patch_worker", "endpoint_ids": [patch_id], "goal": "Test PATCH"},
                        {"name": "read_worker", "endpoint_ids": [get_id], "goal": "Test GET"}]}
                return {"cases": [case]} if name.endswith("patch_worker") else {"cases": []}

        config = {"actors": [{"name": "owner", "role": "Owner"},
                             {"name": "other_user", "role": "Member"}],
            "objects": {"record": {"id": "record-1", "lockVersion": 1,
                "type": "record", "owner_actor": "owner", "markers": [],
                "original_values": {"title": "original"}}}, "allow_mutations": True}
        result = plan_dynamic_tests(VersionedPlanModel(), static, {"app.py": "record endpoint\n"},
                                   config, 2)
        planned_patch = next(item for item in result["cases"] if item["endpoint_id"] == patch_id)
        self.assertEqual(result["plan_source"], "root_agent")
        self.assertEqual(planned_patch["cleanup_request"]["body"]["lockVersion"], "{{verify:lockVersion}}")
        patch_receipt = next(item for item in result["worker_receipts"]
                             if item["task"]["name"] == "patch_worker")
        self.assertEqual(patch_receipt["planned_case_count"], 1)
        self.assertEqual(patch_receipt["rejected_cases"], [])

    def test_worker_side_effect_plan_restores_all_child_fields(self):
        path = "/api/v1/records/{id}"
        get_id, patch_id = "record-get", "record-patch"
        common = {"path": path, "object_type": "record", "identifier_fields": ["id"],
            "owner_or_tenant_fields": ["project_id"], "sensitive_fields": ["title"],
            "authorization_rule": "edit in own project", "evidence": [
                {"file": "app.py", "line": 1, "quote": "record endpoint"}]}
        static = {"endpoints": [
            {**common, "endpoint_id": get_id, "method": "GET", "handler": "show_record",
                "action": "read", "static_assessment": "no_finding", "reason": "Owner read",
                "heuristic_priority": 10, "heuristic_reason": "Configured object read"},
            {**common, "endpoint_id": patch_id, "method": "PATCH", "handler": "update_record",
                "action": "update", "static_assessment": "candidate", "reason": "Updates ancestors",
                "heuristic_priority": 90, "heuristic_reason": "Related object side effect"}]}
        case = {"case_id": "cross-record-derived-update", "endpoint_id": patch_id,
            "kind": "write", "object_alias": "child", "owner_actor": "owner",
            "test_actor": "member", "rationale": "Change child and verify protected ancestor",
            "control_request": {"actor": "owner", "method": "GET", "path": "/api/v1/records/{{object:child.id}}"},
            "test_request": {"actor": "member", "method": "PATCH", "path": "/api/v1/records/{{object:child.id}}",
                "content_type": "json", "body": {"title": "{{probe:unique}}",
                    "estimatedHours": "PT2H", "lockVersion": "{{object:child.lockVersion}}"}},
            "verify_request": {"actor": "owner", "method": "GET", "path": "/api/v1/records/{{object:child.id}}"},
            "cleanup_request": {"actor": "owner", "method": "PATCH", "path": "/api/v1/records/{{object:child.id}}",
                "content_type": "json", "body": {"title": "{{object:child.original_values.title}}",
                    "estimatedHours": "{{object:child.original_values.estimatedHours}}",
                    "lockVersion": "{{verify:lockVersion}}"}},
            "side_effect_checks": [{"object_alias": "parent",
                "request": {"actor": "owner", "method": "GET", "path": "/api/v1/records/{{object:parent.id}}"},
                "fields": ["derivedHours"], "action": "PATCH /api/v1/records/{id}"}]}

        class RelatedObjectPlanModel:
            def ask(self, name, *_args, **_kwargs):
                if name == "dynamic_root_plan":
                    return {"workers": [
                        {"name": "patch_worker", "endpoint_ids": [patch_id], "goal": "Trace parent updates"},
                        {"name": "read_worker", "endpoint_ids": [get_id], "goal": "Build read baseline"}]}
                return {"cases": [case]} if name.endswith("patch_worker") else {"cases": []}

        config = {"actors": [{"name": "owner", "role": "Administrator"},
                             {"name": "member", "role": "Child project Member"}],
            "objects": {
                "child": {"id": 2, "lockVersion": 1, "type": "record", "owner_actor": "owner",
                    "original_values": {"title": "child", "estimatedHours": "PT1H"}},
                "parent": {"id": 1, "type": "record", "owner_actor": "owner",
                    "original_values": {"derivedHours": "PT1H"}}},
            "permission_expectations": [{"actor": "member", "resource": "parent",
                "action": "PATCH /api/v1/records/{id}", "expected": "deny",
                "basis": "Member is not a project member on the parent."}],
            "allow_mutations": True}
        result = plan_dynamic_tests(RelatedObjectPlanModel(), static,
            {"app.py": "record endpoint\n"}, config, 2)
        planned_patch = next(item for item in result["cases"] if item["endpoint_id"] == patch_id)
        self.assertEqual(result["plan_source"], "root_agent")
        self.assertEqual(planned_patch["side_effect_checks"][0]["object_alias"], "parent")
        patch_receipt = next(item for item in result["worker_receipts"]
                             if item["task"]["name"] == "patch_worker")
        self.assertEqual(patch_receipt["rejected_cases"], [])


if __name__ == "__main__":
    unittest.main()
