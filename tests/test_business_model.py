import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from overauth.business_model import extract_business_model, planning_context
from overauth.engine import load_business_documents


class BusinessModelExtractionTests(unittest.TestCase):
    def test_root_review_can_ground_a_worker_claim_with_its_own_valid_citation(self):
        docs = "Only the project owner may read this report."
        units = [{"id": "docs/access.md#L1-1", "file": "docs/access.md",
            "start_line": 1, "source": f"1: {docs}"}]
        citation = {"file": "docs/access.md", "line": 1, "quote": docs}

        class Model:
            def ask(self, name, system, user, schema, max_tokens):
                if name == "business_model_root_plan":
                    return {"workers": [{"name": "access_reader",
                        "group_ids": ["business_group_001"],
                        "focus": "Extract the documented record access rule."}]}
                if name.startswith("temporary_document_reader:"):
                    return {"rules": [{"statement": "Only the project owner may read this report.",
                        "kind": "authorization", "evidence": []}]}
                if name.startswith("business_model_document_root_review:"):
                    return {"decisions": [{"rule_id": "document_rule_001",
                        "status": "supported", "reason": "The source states owner-only access.",
                        "evidence": [citation]}], "additions": []}
                raise AssertionError(name)

        graph = extract_business_model(Model(), units, {}, {"docs/access.md": docs}, 1)
        rule, = graph["rules"]
        self.assertEqual(graph["status"], "extracted")
        self.assertEqual(rule["evidence_status"], "grounded")
        self.assertEqual(rule["root_review_status"], "supported")
        self.assertEqual(rule["evidence"], [citation])
        self.assertEqual(rule["claim_kind"], "documented_intent")
        context = planning_context(graph, sources={"docs/access.md": docs})
        self.assertEqual(context["rules"][0]["id"], rule["id"])

    def test_document_reader_uses_section_units_and_root_adds_missed_rule(self):
        docs = "# Access\nOnly owners may read reports.\n\n# Notifications\nDraft mode sends no invitations."
        units = [{"id": "docs/access.md#L1-5", "file": "docs/access.md",
            "start_line": 1, "source": "1: # Access\n2: Only owners may read reports.\n"
                "3: \n4: # Notifications\n5: Draft mode sends no invitations."}]
        owner = {"file": "docs/access.md", "line": 2,
            "quote": "Only owners may read reports."}
        notifications = {"file": "docs/access.md", "line": 5,
            "quote": "Draft mode sends no invitations."}

        class Model:
            def ask(self, name, system, user, schema, max_tokens):
                if name == "business_model_root_plan":
                    return {"workers": [{"name": "reader",
                        "group_ids": ["business_group_001"], "focus": "Read access and draft rules."}]}
                if name.startswith("temporary_document_reader:"):
                    self.source_lines = user["source_units"]
                    return {"rules": [{"statement": "Only owners may read reports.",
                        "kind": "authorization", "evidence": [owner]}]}
                if name.startswith("business_model_document_root_review:"):
                    return {"decisions": [{"rule_id": "document_rule_001",
                        "status": "supported", "reason": "Citation supports the complete rule.",
                        "evidence": [owner]}],
                        "additions": [{"statement": "Draft mode sends no invitations.",
                            "kind": "notification", "evidence": [notifications]}]}
                raise AssertionError(name)

        model = Model()
        graph = extract_business_model(model, units, {}, {"docs/access.md": docs}, 1)
        self.assertEqual(graph["status"], "extracted")
        self.assertEqual([line.split(":", 1)[0] for line in
            model.source_lines[0]["lines"].splitlines()], ["1", "2", "3", "4", "5"])
        self.assertEqual(graph["root_review_summary"]["added_claim_count"], 1)
        self.assertEqual(len(graph["rules"]), 2)
        self.assertEqual({rule["root_review_status"] for rule in graph["rules"]},
                         {"supported", "root_added"})
        self.assertEqual({rule["rule_type"] for rule in graph["rules"]},
                         {"authorization", "notification"})

    def test_root_rechecks_only_claims_omitted_from_its_first_decision(self):
        docs = "Owners may read reports.\nDraft meetings send no invitations."
        units = [{"id": "docs/access.md#L1-2", "file": "docs/access.md",
            "start_line": 1, "source": "1: Owners may read reports.\n"
                "2: Draft meetings send no invitations."}]
        owner = {"file": "docs/access.md", "line": 1,
            "quote": "Owners may read reports."}
        draft = {"file": "docs/access.md", "line": 2,
            "quote": "Draft meetings send no invitations."}

        class Model:
            def __init__(self):
                self.recovery_called = False

            def ask(self, name, system, user, schema, max_tokens):
                if name == "business_model_root_plan":
                    return {"workers": [{"name": "reader",
                        "group_ids": ["business_group_001"], "focus": "Read both rules."}]}
                if name.startswith("temporary_document_reader:"):
                    return {"rules": [
                        {"statement": "Owners may read reports.", "kind": "authorization",
                         "evidence": [owner]},
                        {"statement": "Draft meetings send no invitations.",
                         "kind": "notification", "evidence": [draft]},
                    ]}
                if name.startswith("business_model_document_root_review_recovery:"):
                    self.recovery_called = True
                    self.assert_recovery(user, schema, draft)
                    return {"decisions": [{"rule_id": "document_rule_002",
                        "status": "supported", "reason": "Citation supports this rule.",
                        "evidence": [draft]}], "additions": []}
                if name.startswith("business_model_document_root_review:"):
                    return {"decisions": [{"rule_id": "document_rule_001",
                        "status": "supported", "reason": "Citation supports this rule.",
                        "evidence": [owner]}], "additions": []}
                raise AssertionError(name)

            @staticmethod
            def assert_recovery(user, schema, expected_citation):
                assert [row["rule_id"] for row in user["worker_rules"]] == ["document_rule_002"]
                assert schema["properties"]["decisions"]["minItems"] == 1
                assert schema["properties"]["decisions"]["uniqueItems"] is True
                assert schema["properties"]["decisions"]["items"]["properties"]["rule_id"]["enum"] == [
                    "document_rule_002"]
                evidence_schema = schema["properties"]["decisions"]["items"]["properties"]["evidence"]
                assert evidence_schema["minItems"] == 1
                assert set(evidence_schema["items"]["properties"]) == {"file", "line"}
                assert expected_citation["quote"] in user["source_units"][0]["lines"]

        model = Model()
        graph = extract_business_model(model, units, {}, {"docs/access.md": docs}, 1)
        self.assertTrue(model.recovery_called)
        self.assertEqual(graph["status"], "extracted")
        self.assertEqual(graph["root_review_summary"]["unreviewed_claim_count"], 0)
        self.assertEqual(graph["root_review_summary"]["reviewed_claim_count"], 2)

    def test_document_loader_reads_project_docs_and_skips_hidden_and_test_docs(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "docs").mkdir()
            (root / ".github").mkdir()
            (root / "tests").mkdir()
            (root / "docs" / "access.md").write_text(
                'Only owners may read reports.\npassword: "fixture-secret"\n', encoding="utf-8")
            (root / ".github" / "CONTRIBUTING.md").write_text(
                "Development instructions.", encoding="utf-8")
            (root / "tests" / "scenario.md").write_text(
                "Test fixture text.", encoding="utf-8")

            documents, skipped = load_business_documents(root, [], [], [])

        self.assertEqual(list(documents), ["docs/access.md"])
        self.assertIn("[REDACTED]", documents["docs/access.md"])
        self.assertIn(".github/CONTRIBUTING.md", skipped)
        self.assertIn("tests/scenario.md", skipped)

    def test_model_builds_a_cited_graph_and_keeps_claim_sources_separate(self):
        code = ("class Project:\nif project.owner_id == actor.id:\n"
                "    total = sum(item.cost for item in project.items)\n    return total")
        docs = "Only the project owner may read this report."
        units = [
            {"id": "app.py#L1-4", "file": "app.py", "start_line": 1,
             "source": "1: class Project:\n2: if project.owner_id == actor.id:\n"
                "3:     total = sum(item.cost for item in project.items)\n4:     return total"},
            {"id": "docs/access.md#L1-1", "file": "docs/access.md", "start_line": 1,
             "source": "1: Only the project owner may read this report."},
        ]

        class Model:
            timeout = 240

            def __init__(self):
                self.calls = []

            def ask(self, name, system, user, schema, max_tokens):
                self.calls.append(name)
                if name == "business_model_root_plan":
                    group_ids = [group["id"] for group in user["source_groups"]]
                    return {"workers": [{"name": "project_access_mapper",
                        "group_ids": group_ids,
                        "focus": "Connect project ownership and report access."}]}
                if name.startswith("business_model_root_review:"):
                    reviews = []
                    for claim in user["worker_claims"]:
                        evidence = claim["claim"].get("evidence", [])
                        needs_review = claim["claim_id"] in {"rule_001", "rule_003"}
                        reviews.append({"claim_id": claim["claim_id"],
                            "status": "needs_review" if needs_review else "supported",
                            "reason": "The citation does not prove this authorization branch."
                                if needs_review else "Citation supports this claim.",
                            "evidence": evidence[:1]})
                    return {"summary": "Reviewed source and worker claims.",
                        "concept_reviews": [item for item in reviews
                            if item["claim_id"].startswith("concept_")],
                        "rule_reviews": [item for item in reviews
                            if item["claim_id"].startswith("rule_")],
                        "unknown_reviews": [item for item in reviews
                            if item["claim_id"].startswith("unknown_")],
                        "additional_concepts": [],
                        "additional_rules": [{"subject": "Project", "relationship": "owns",
                            "object": "cost total", "action": "calculate", "rule_type": "calculation",
                            "condition": "project items are present", "result": "sum child item costs",
                            "exceptions": "", "fields_involved": ["items", "cost", "total"],
                            "effect": "conditional", "claim_kind": "source_behavior",
                            "confidence": "high", "dynamic_question": "Can another actor alter an item before total calculation?",
                            "evidence": [{"file": "app.py", "line": 3,
                                "quote": "    total = sum(item.cost for item in project.items)"}]}],
                        "additional_unknowns": [], "coverage_gaps": [{
                            "dimension": "aggregation boundary",
                            "description": "Verify the result when the child collection is empty.",
                            "evidence": [{"file": "app.py", "line": 3,
                                "quote": "    total = sum(item.cost for item in project.items)"}]}]}
                return {
                    "summary": "Project ownership constrains report reads.",
                    "concepts": [{"name": "Project", "kind": "resource",
                        "description": "A project owned by an actor.", "aliases": ["project"],
                        "confidence": "high", "evidence": [{"file": "app.py", "line": 1,
                            "quote": "class Project:"}]}],
                    "rules": [
                        {"subject": "project owner", "relationship": "owns", "object": "Project",
                         "action": "read report", "condition": "owner_id equals actor id",
                         "rule_type": "authorization", "result": "report is returned",
                         "exceptions": "", "fields_involved": ["owner_id", "actor.id"],
                         "effect": "allow", "claim_kind": "source_behavior", "confidence": "high",
                         "dynamic_question": "Can a different project member read this report?",
                         "evidence": [{"file": "app.py", "line": 2,
                             "quote": "if project.owner_id == actor.id:"}]},
                        {"subject": "project owner", "relationship": "owns", "object": "Project",
                         "action": "read report", "condition": "owner_id equals actor id",
                         "rule_type": "authorization", "result": "only the owner should read the report",
                         "exceptions": "", "fields_involved": ["project owner"],
                         "effect": "deny", "claim_kind": "documented_intent", "confidence": "high",
                         "dynamic_question": "Does the application enforce the documented owner-only rule?",
                         "evidence": [{"file": "docs/access.md", "line": 1,
                             "quote": "Only the project owner may read this report."}]},
                        {"subject": "project member", "relationship": "member_of", "object": "Project",
                         "action": "read report", "condition": "membership may grant access",
                         "rule_type": "authorization", "result": "unknown", "exceptions": "",
                         "fields_involved": ["membership"],
                         "effect": "conditional", "claim_kind": "model_inference", "confidence": "low",
                         "dynamic_question": "Does membership grant report access?",
                         "evidence": [{"file": "app.py", "line": 4,
                             "quote": "    return total"}]},
                        {"subject": "unverified role", "relationship": "can_access", "object": "Project",
                         "action": "read report", "condition": "", "effect": "allow",
                         "rule_type": "authorization", "result": "report is returned",
                         "exceptions": "", "fields_involved": [],
                         "claim_kind": "source_behavior", "confidence": "high",
                         "dynamic_question": "", "evidence": [{"file": "app.py", "line": 99,
                             "quote": "not present"}]},
                    ],
                    "unknowns": [{"question": "Can a project member read another owner's report?",
                        "related_concepts": ["project member", "Project"],
                        "why_it_matters": "The tenant and ownership boundary may differ.",
                        "evidence": [{"file": "docs/access.md", "line": 1,
                            "quote": "Only the project owner may read this report."}]}],
                }

        model = Model()
        graph = extract_business_model(model, units, {"app.py": code},
            {"docs/access.md": docs}, max_workers=3)

        self.assertEqual(graph["status"], "partial")
        self.assertEqual(graph["root_plan_source"], "root_agent")
        self.assertEqual(graph["worker_count"], 1)
        self.assertEqual(graph["grounded_rule_count"], 4)
        self.assertEqual(graph["ungrounded_rule_count"], 1)
        self.assertEqual(len(graph["conflicts"]), 1)
        self.assertEqual(model.calls[0], "business_model_root_plan")
        self.assertIn("business_model_root_review:project_access_mapper", model.calls)
        self.assertEqual(graph["worker_receipts"][0]["root_review_status"], "incomplete")
        self.assertEqual(graph["root_review_summary"]["unreviewed_claim_count"], 1)
        self.assertEqual(graph["root_review_summary"]["needs_review_claim_count"], 2)
        formula = next(rule for rule in graph["rules"] if rule["rule_type"] == "calculation")
        self.assertEqual(formula["result"], "sum child item costs")
        self.assertEqual(formula["extraction_stage"], "root_review")

        endpoint = {"path": "/project/{id}/report", "handler": "get_project_report",
            "action": "read", "object_type": "Project", "authorization_rule": "owner",
            "reason": "project owner report", "evidence": [{"file": "app.py", "line": 1,
                "quote": "class Project:"}]}
        context = planning_context(graph, endpoint, sources={"app.py": code,
            "docs/access.md": docs})
        claims = {item["claim_kind"] for item in context["rules"]}
        self.assertEqual(claims, {"documented_intent", "source_behavior"})
        challenged = [item for item in context["hypotheses_to_verify"]
                      if item["root_review_status"] == "needs_review"]
        self.assertEqual(len(context["hypotheses_to_verify"]), 2)
        self.assertEqual(challenged[0]["root_review_status"], "needs_review")
        self.assertEqual(len(context["unknowns"]), 1)
        self.assertFalse(any(item["subject"] == "unverified role"
            for item in context["rules"] + context["hypotheses_to_verify"]))
        calculation = next(item for item in context["rules"]
                           if item["rule_type"] == "calculation")
        self.assertEqual(calculation["fields_involved"], ["items", "cost", "total"])
        self.assertIn("total = sum(item.cost", "\n".join(
            calculation["original_source_context"][0]["lines"]))
        self.assertEqual(context["root_review_findings"][0]["dimension"],
                         "aggregation boundary")
        self.assertEqual(context["root_review_findings"][0]["scope_type"],
                         "assigned_source_units")
        self.assertTrue(context["root_review_findings"][0]["source_scope"])
        self.assertIn("only to its listed assigned source ranges", context["note"])

    def test_root_review_error_is_visible_and_does_not_discard_worker_output(self):
        source = "def get_record(actor, record):\n    return record"
        units = [{"id": "app.py#L1-2", "file": "app.py", "start_line": 1,
            "source": "1: def get_record(actor, record):\n2:     return record"}]

        class FailingReviewModel:
            def ask(self, name, system, user, schema, max_tokens):
                if name == "business_model_root_plan":
                    return {"workers": [{"name": "record_reader",
                        "group_ids": ["business_group_001"], "focus": "Trace record read."}]}
                if name.startswith("business_model_root_review:"):
                    raise RuntimeError("review service unavailable")
                return {"summary": "Found a record read.", "concepts": [],
                    "rules": [{"subject": "actor", "relationship": "can_access",
                        "object": "record", "action": "read", "rule_type": "authorization",
                        "condition": "unknown", "result": "record returned", "exceptions": "",
                        "fields_involved": ["record"], "effect": "unknown",
                        "claim_kind": "unknown", "confidence": "low",
                        "dynamic_question": "Can another actor read this record?",
                        "evidence": [{"file": "app.py", "line": 2,
                            "quote": "    return record"}]}], "unknowns": []}

        graph = extract_business_model(FailingReviewModel(), units, {"app.py": source}, {}, 1)
        receipt, = graph["worker_receipts"]
        self.assertEqual(graph["status"], "partial")
        self.assertEqual(graph["grounded_rule_count"], 1)
        self.assertEqual(receipt["root_review_status"], "error")
        self.assertEqual(receipt["unreviewed_claim_count"], 1)
        self.assertEqual(graph["root_review_summary"]["partial_task_count"], 1)


class CrossWorkerReconciliationTests(unittest.TestCase):
    """The Root adjudication loop over rules that different workers produced."""

    FILLER = "\n".join(f"# module filler line {number:03d} padding for group split"
                       for number in range(1, 201))
    CHECK = "if project.owner_id == actor.id:"
    CHECK_LINE = 201

    def _fixtures(self):
        code_a = f"{self.FILLER}\n{self.CHECK}\n    return report"
        code_b = f"{self.FILLER}\n{self.CHECK}\n    return report"
        units = [
            {"id": f"app1.py#L1-{self.CHECK_LINE + 1}", "file": "app1.py",
             "start_line": 1, "source": "\n".join(
                 f"{number}: {line}" for number, line in
                 enumerate(code_a.splitlines(), 1))},
            {"id": f"app2.py#L1-{self.CHECK_LINE + 1}", "file": "app2.py",
             "start_line": 1, "source": "\n".join(
                 f"{number}: {line}" for number, line in
                 enumerate(code_b.splitlines(), 1))},
        ]
        proof_a = {"file": "app1.py", "line": self.CHECK_LINE, "quote": self.CHECK}
        proof_b = {"file": "app2.py", "line": self.CHECK_LINE, "quote": self.CHECK}
        rule_a = {"subject": "project owner", "relationship": "owns", "object": "Project",
            "action": "read report", "rule_type": "authorization",
            "condition": "owner_id equals actor id", "result": "report is returned",
            "exceptions": "", "fields_involved": ["owner_id"], "effect": "allow",
            "claim_kind": "source_behavior", "confidence": "high",
            "dynamic_question": "Can another actor read the report?", "evidence": [proof_a]}
        rule_b = {"subject": "project owner", "relationship": "owns", "object": "Project",
            "action": "read report", "rule_type": "authorization",
            "condition": "owner_id matches the actor", "result": "report is returned to owner",
            "exceptions": "", "fields_involved": ["owner_id"], "effect": "allow",
            "claim_kind": "source_behavior", "confidence": "high",
            "dynamic_question": "", "evidence": [proof_b]}
        return units, {"app1.py": code_a, "app2.py": code_b}, rule_a, rule_b

    def _model(self, reconcile, worker_rule_b, reader=None, recovery=None):
        units, _, rule_a, _ = self._fixtures()

        class Model:
            def __init__(self):
                self.calls = []

            def ask(self, name, system, user, schema, max_tokens):
                self.calls.append(name)
                if name == "business_model_root_plan":
                    group_ids = [group["id"] for group in user["source_groups"]]
                    return {"workers": [
                        {"name": "worker_a", "group_ids": group_ids[:1],
                         "focus": "Ownership rules."},
                        {"name": "worker_b", "group_ids": group_ids[1:],
                         "focus": "Access rules."}]}
                if name.startswith("temporary_business_model_worker:worker_a"):
                    return {"summary": "Ownership.", "concepts": [],
                        "rules": [rule_a], "unknowns": []}
                if name.startswith("temporary_business_model_worker:worker_b"):
                    return {"summary": "Access.", "concepts": [],
                        "rules": [worker_rule_b], "unknowns": []}
                if name.startswith("business_model_root_review:"):
                    return {"summary": "Reviewed.", "coverage_gaps": [],
                        "concept_reviews": [], "unknown_reviews": [],
                        "rule_reviews": [{"claim_id": "rule_001", "status": "supported",
                            "reason": "Citation supports the claim.",
                            "evidence": user["worker_claims"][0]["claim"]["evidence"][:1]}],
                        "additional_concepts": [], "additional_rules": [],
                        "additional_unknowns": []}
                if name == "business_model_root_reconcile":
                    return reconcile
                if name == "business_model_root_reconcile_recovery":
                    return recovery if recovery is not None else {"decisions": []}
                if name.startswith("temporary_reconciliation_reader:"):
                    return reader
                raise AssertionError(name)

        return Model()

    def test_cross_worker_duplicate_rules_are_merged_with_combined_evidence(self):
        units, sources, rule_a, rule_b = self._fixtures()
        model = self._model({"decisions": [{"group_id": "recon_group_001",
            "disposition": "merge", "reason": "Both state owner-only reads.",
            "claim_ids": ["recon_claim_001", "recon_claim_002"]}]}, rule_b)

        graph = extract_business_model(model, units, sources, {}, 2)

        rule, = graph["rules"]
        self.assertEqual(graph["status"], "extracted")
        self.assertEqual(len(rule["evidence"]), 2)
        self.assertEqual(rule["source_tasks"], ["worker_a", "worker_b"])
        self.assertEqual(rule["reconciliation"]["disposition"], "merge")
        self.assertEqual(rule["reconciliation"]["merged_claim_ids"], ["recon_claim_002"])
        self.assertEqual(graph["reconciliation"]["status"], "completed")
        self.assertEqual(graph["reconciliation"]["merged_claim_count"], 1)
        self.assertEqual(graph["reconciliation"]["pending_groups"], [])
        context = planning_context(graph, sources=sources)
        self.assertEqual(len(context["rules"]), 1)
        self.assertEqual(context["reconciliation_pending"], [])
        self.assertIn("not as findings", context["note"])

    def test_cross_worker_conflict_keeps_both_rules_and_records_reason(self):
        units, sources, rule_a, rule_b = self._fixtures()
        model = self._model({"decisions": [{"group_id": "recon_group_001",
            "disposition": "conflict",
            "reason": "One worker allows members; the other restricts to owners.",
            "claim_ids": ["recon_claim_001", "recon_claim_002"]}]}, rule_b)

        graph = extract_business_model(model, units, sources, {}, 2)

        self.assertEqual(len(graph["rules"]), 2)
        self.assertEqual(len(graph["conflicts"]), 1)
        self.assertIn("Cross-worker reconciliation", graph["conflicts"][0]["description"])
        self.assertIn("restricts to owners", graph["conflicts"][0]["description"])
        self.assertEqual(len(graph["conflicts"][0]["rule_ids"]), 2)
        self.assertEqual({rule["reconciliation"]["disposition"] for rule in graph["rules"]},
                         {"conflict"})
        self.assertEqual(graph["reconciliation"]["conflict_group_count"], 1)

    def test_verification_reader_demotes_an_unsupported_claim(self):
        units, sources, rule_a, rule_b = self._fixtures()
        reader = {"claims": [
            {"claim_id": "recon_claim_001", "status": "supported",
             "reason": "The line states the owner check.",
             "evidence": [{"file": "app1.py", "line": self.CHECK_LINE,
                 "quote": self.CHECK}]},
            {"claim_id": "recon_claim_002", "status": "unsupported",
             "reason": "The shown lines never state this rule.",
             "evidence": [{"file": "app2.py", "line": self.CHECK_LINE,
                 "quote": self.CHECK}]}]}
        model = self._model({"decisions": [{"group_id": "recon_group_001",
            "disposition": "needs_source_check", "reason": "Wording differs.",
            "claim_ids": ["recon_claim_001", "recon_claim_002"]}]}, rule_b, reader=reader)

        graph = extract_business_model(model, units, sources, {}, 2)

        demoted = next(rule for rule in graph["rules"]
                       if rule["source_tasks"] == ["worker_b"])
        kept = next(rule for rule in graph["rules"]
                    if rule["source_tasks"] == ["worker_a"])
        self.assertEqual(demoted["root_review_status"], "needs_review")
        self.assertIn("Cross-worker verification", demoted["root_review_reason"])
        self.assertEqual(kept["root_review_status"], "supported")
        self.assertEqual(graph["reconciliation"]["demoted_claim_count"], 1)
        self.assertEqual(graph["reconciliation"]["verified_claim_count"], 1)
        receipt, = graph["reconciliation"]["verification_receipts"]
        self.assertEqual(receipt["group_id"], "recon_group_001")
        context = planning_context(graph, sources=sources)
        self.assertEqual([item["id"] for item in context["rules"]], [kept["id"]])

    def test_unquoted_verification_verdict_is_not_adopted(self):
        units, sources, rule_a, rule_b = self._fixtures()
        reader = {"claims": [
            {"claim_id": "recon_claim_001", "status": "supported",
             "reason": "ok", "evidence": []},
            {"claim_id": "recon_claim_002", "status": "unsupported",
             "reason": "not stated", "evidence": [{"file": "app2.py", "line": self.CHECK_LINE,
                 "quote": "line that does not exist verbatim"}]}]}
        model = self._model({"decisions": [{"group_id": "recon_group_001",
            "disposition": "needs_source_check", "reason": "Wording differs.",
            "claim_ids": ["recon_claim_001", "recon_claim_002"]}]}, rule_b, reader=reader)

        graph = extract_business_model(model, units, sources, {}, 2)

        self.assertEqual(graph["reconciliation"]["demoted_claim_count"], 0)
        self.assertEqual(graph["reconciliation"]["unclear_claim_count"], 2)
        self.assertEqual({rule["root_review_status"] for rule in graph["rules"]},
                         {"supported"})

    def test_undecided_group_gets_one_recovery_then_stays_pending(self):
        units, sources, rule_a, rule_b = self._fixtures()
        model = self._model({"decisions": []}, rule_b, recovery={"decisions": []})

        graph = extract_business_model(model, units, sources, {}, 2)

        self.assertIn("business_model_root_reconcile_recovery", model.calls)
        self.assertEqual(graph["reconciliation"]["status"], "partial")
        pending, = graph["reconciliation"]["pending_groups"]
        self.assertEqual(pending["group_id"], "recon_group_001")
        self.assertEqual(pending["claim_ids"], ["recon_claim_001", "recon_claim_002"])
        self.assertEqual(pending["reason"], "no valid Root decision")
        self.assertEqual(len(graph["rules"]), 2)
        context = planning_context(graph, sources=sources)
        self.assertEqual(len(context["reconciliation_pending"]), 1)
        self.assertEqual(context["reconciliation_pending"][0]["subjects"],
                         ["project owner"])

    def test_recovery_decision_completes_an_omitted_group(self):
        units, sources, rule_a, rule_b = self._fixtures()
        model = self._model({"decisions": []}, rule_b,
            recovery={"decisions": [{"group_id": "recon_group_001",
                "disposition": "distinct", "reason": "Different conditions.",
                "claim_ids": ["recon_claim_001", "recon_claim_002"]}]})

        graph = extract_business_model(model, units, sources, {}, 2)

        self.assertEqual(graph["reconciliation"]["status"], "completed")
        self.assertEqual(graph["reconciliation"]["pending_groups"], [])
        self.assertEqual(len(graph["rules"]), 2)

    def test_mixed_claim_kind_merge_is_rejected_and_left_pending(self):
        units, sources, rule_a, _ = self._fixtures()
        docs = "Only the project owner may read this report."
        units = [units[0]]
        doc_rule = {"statement": "Only the project owner may read this report.",
            "kind": "authorization", "evidence": [{"file": "docs.md", "line": 1}]}

        class Model:
            def __init__(self):
                self.calls = []

            def ask(self, name, system, user, schema, max_tokens):
                self.calls.append(name)
                if name == "business_model_root_plan":
                    return {"workers": [
                        {"name": "worker_a", "group_ids": ["business_group_001"],
                         "focus": "Ownership rules."},
                        {"name": "worker_b", "group_ids": ["business_group_002"],
                         "focus": "Documented access rules."}]}
                if name.startswith("temporary_business_model_worker:worker_a"):
                    return {"summary": "Ownership.", "concepts": [],
                        "rules": [rule_a], "unknowns": []}
                if name.startswith("temporary_document_reader:worker_b"):
                    return {"rules": [doc_rule]}
                if name.startswith("business_model_root_review:worker_a"):
                    return {"summary": "Reviewed.", "coverage_gaps": [],
                        "concept_reviews": [], "unknown_reviews": [],
                        "rule_reviews": [{"claim_id": "rule_001", "status": "supported",
                            "reason": "Citation supports the claim.",
                            "evidence": user["worker_claims"][0]["claim"]["evidence"][:1]}],
                        "additional_concepts": [], "additional_rules": [],
                        "additional_unknowns": []}
                if name.startswith("business_model_document_root_review:worker_b"):
                    return {"decisions": [{"rule_id": "document_rule_001",
                        "status": "supported", "reason": "Cited line supports the rule.",
                        "evidence": [{"file": "docs.md", "line": 1}]}], "additions": []}
                if name == "business_model_root_reconcile":
                    return {"decisions": [{"group_id": "recon_group_001",
                        "disposition": "merge", "reason": "Same rule.",
                        "claim_ids": ["recon_claim_001", "recon_claim_002"]}]}
                if name == "business_model_root_reconcile_recovery":
                    return {"decisions": []}
                raise AssertionError(name)

        graph = extract_business_model(Model(), units, sources,
            {"docs.md": docs}, 2)

        self.assertEqual(len(graph["rules"]), 2)
        kinds = {rule["claim_kind"] for rule in graph["rules"]}
        self.assertEqual(kinds, {"source_behavior", "documented_intent"})
        self.assertEqual(graph["reconciliation"]["pending_groups"][0]["group_id"],
                         "recon_group_001")
        self.assertEqual(graph["reconciliation"]["merged_claim_count"], 0)

    def test_decision_referencing_claims_outside_its_group_is_ignored(self):
        units, sources, rule_a, rule_b = self._fixtures()
        model = self._model({"decisions": [{"group_id": "recon_group_001",
            "disposition": "merge", "reason": "Same rule.",
            "claim_ids": ["recon_claim_001", "recon_claim_999"]}]}, rule_b)

        graph = extract_business_model(model, units, sources, {}, 2)

        self.assertEqual(len(graph["rules"]), 2)
        self.assertEqual(graph["reconciliation"]["pending_groups"][0]["reason"],
                         "no valid Root decision")


class PlanningContextEntityRankingTests(unittest.TestCase):
    """Entity matching keeps endpoint-relevant rules that term overlap misses."""

    def _rule(self, rule_id, subject, obj, action="read", extra=None):
        rule = {"id": rule_id, "subject": subject, "relationship": "owns", "object": obj,
            "action": action, "rule_type": "authorization", "condition": "", "result": "",
            "exceptions": "", "fields_involved": [], "effect": "allow",
            "claim_kind": "source_behavior", "confidence": "high",
            "root_review_status": "supported", "evidence": [], "evidence_status": "grounded"}
        rule.update(extra or {})
        return rule

    def test_entity_match_survives_and_outranks_term_overlap(self):
        graph = {"rules": [
            # Shares no whole term with the endpoint text but its subject names the entity.
            self._rule("rule_entity", "invoicelineapprover", "InvoiceLine"),
            # Shares terms with the endpoint but is about another resource.
            self._rule("rule_noise", "reader", "AuditLog", action="export",
                extra={"evidence": [{"file": "other.py", "line": 1, "quote": "x"}]}),
        ]}
        endpoint = {"path": "/api/v3/invoices/{id}", "handler": "fetch",
            "action": "read", "object_type": "Invoice", "authorization_rule": "",
            "reason": ""}
        context = planning_context(graph, endpoint, limit=2)
        ids = [item["id"] for item in context["rules"]]
        self.assertIn("rule_entity", ids)
        self.assertNotIn("rule_noise", ids)

    def test_chinese_entity_match_ranks_first(self):
        graph = {"rules": [
            self._rule("rule_owner", "工单负责人", "工单", action="指派"),
            self._rule("rule_other", "导出", "审计日志", action="导出"),
        ]}
        endpoint = {"path": "/api/v3/tickets/{id}", "handler": "assign",
            "action": "assign", "object_type": "工单", "authorization_rule": "",
            "reason": ""}
        context = planning_context(graph, endpoint, limit=2)
        self.assertEqual(context["rules"][0]["id"], "rule_owner")


if __name__ == "__main__":
    unittest.main()
