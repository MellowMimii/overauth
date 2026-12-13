import unittest

from overauth.permissions import score_snapshot


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.key = {"actor": "reader", "resource": "record", "action": "GET /records"}
        self.rule = {**self.key, "expected": "allow", "basis": "Sharing settings"}
        self.policy = {"snapshot": "shared", "permission_expectations": [self.rule]}

    def test_report_and_workflow_evidence_get_same_grade(self):
        row = {**self.key, "observed": "allowed"}
        evidence = {"snapshot": "shared", "observations": [row]}
        report = {"snapshot": "shared", "exploration_graph": {"executed_cases": [
            {"permission": {**row, "verdict": "untrusted old verdict"}}]}}
        self.assertEqual(score_snapshot(self.policy, evidence), score_snapshot(self.policy, report))
        self.assertEqual(score_snapshot(self.policy, report)["counts"], {"as_expected": 1})

    def test_uncovered_and_unexpected_rule_are_visible(self):
        row = {**self.key, "actor": "absent", "observed": "allowed"}
        results = score_snapshot(self.policy, {"snapshot": "shared", "observations": [row]})["results"]
        self.assertEqual({(r["observed"], r["expected"]) for r in results},
                         {("not_run", "allow"), ("allowed", "unknown")})
        self.assertTrue(all(r["verdict"] == "inconclusive" for r in results))

    def test_ambiguous_or_mismatched_inputs_are_rejected(self):
        with self.assertRaises(ValueError):
            score_snapshot(self.policy, {"snapshot": "private", "observations": []})
        duplicate = {**self.policy, "permission_expectations": [self.rule, self.rule]}
        with self.assertRaises(ValueError):
            score_snapshot(duplicate, {"snapshot": "shared", "observations": []})

    def test_allowed_account_denied(self):
        row = {**self.key, "observed": "denied"}
        self.assertEqual(score_snapshot(self.policy, {"snapshot": "shared", "observations": [row]})["counts"],
                         {"unexpected_denial": 1})
