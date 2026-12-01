from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from invariant_coverage import validate
from library import read


class InvariantCoverageTests(unittest.TestCase):
    def setUp(self):
        self.row = {"id": "INV-1", "kind": "liveness", "owner": "service owner",
                    "statement": "Pending change resolves", "boundary": "scheduler and worker",
                    "assumptions": "worker becomes available", "bound": "10 logical ticks",
                    "checks": {"pr": ["RECOVERY"], "release": ["CRASH"]}}
        self.inventory = {"scope": "worker reconfiguration", "invariants": [self.row]}
        self.pr = {"required": ["RECOVERY"]}
        self.release = {"required": ["RECOVERY", "CRASH"]}

    def test_complete_plan(self):
        self.assertEqual(validate(self.inventory, self.pr, self.release), 1)

    def test_missing_or_optional_pr_check(self):
        for plan in ({"required": []}, {"required": [], "optional": ["RECOVERY"]}):
            with self.subTest(plan=plan), self.assertRaisesRegex(ValueError, "mandatory PR"):
                validate(self.inventory, plan, self.release)

    def test_missing_release_check(self):
        with self.assertRaisesRegex(ValueError, "mandatory release"):
            validate(self.inventory, self.pr, {"required": ["RECOVERY"]})

    def test_empty_inventory_needs_reason(self):
        inventory = {"scope": "pure helper", "invariants": []}
        with self.assertRaisesRegex(ValueError, "not_applicable_reason"):
            validate(inventory, self.pr, self.release)
        inventory["not_applicable_reason"] = "No shared state or lifecycle in this isolated helper"
        self.assertEqual(validate(inventory, self.pr, self.release), 0)

    def test_untested_invariant_and_duplicate_ids_rejected(self):
        with self.assertRaisesRegex(ValueError, "duplicate"):
            validate({"scope": "x", "invariants": [self.row, deepcopy(self.row)]}, self.pr, self.release)
        self.row["checks"] = {"pr": [], "release": []}
        with self.assertRaisesRegex(ValueError, "missing or duplicated checks"):
            validate(self.inventory, self.pr, self.release)

    def test_expensive_only_and_temporal_contract_need_reasons(self):
        self.row["checks"] = {"pr": [], "release": ["CRASH"]}
        with self.assertRaisesRegex(ValueError, "cost_reason"):
            validate(self.inventory, self.pr, self.release)
        self.row["cost_reason"] = "Requires dedicated external hardware"
        self.assertEqual(validate(self.inventory, self.pr, self.release), 1)
        del self.row["bound"]
        with self.assertRaises(KeyError):
            validate(self.inventory, self.pr, self.release)

    def test_committed_example_plans(self):
        root = Path(__file__).resolve().parents[1] / "examples/reconfiguration"
        self.assertEqual(validate(read(root / "invariants.json"), read(root / "pr-plan.json"),
                                  read(root / "release-plan.json")), 4)
