import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from library import STATUSES, read
from release_gate import evaluate


class CandidateGate(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "order"
        shutil.copytree(ROOT / "examples/order", self.root)
        self.plan = read(self.root / "release-plan.json")
        self.report = read(self.root / "release-results.json")

    def review(self):
        return evaluate(self.plan, self.report, self.root, "store.py")

    def test_existing_receipt_and_independent_plan(self):
        self.assertEqual(self.review(), [])
        self.plan["required"].append("RESTORE")
        self.assertEqual(self.review(), ["RESTORE: NOT_RUN"])
        self.plan["required"].remove("RESTORE")
        self.plan["optional"] = ["RESTORE"]
        self.report["open_blockers"].append("INC-1")
        self.assertEqual(self.review(), ["INC-1"])

    def test_required_nonpassing_results_and_optional_reason(self):
        for status in sorted(STATUSES - {"PASS"}):
            with self.subTest(status=status):
                self.report["checks"]["ORD-001"] = {"status": status, "reason": "fixture"}
                self.assertEqual(self.review(), [f"ORD-001: {status}"])
        self.plan["optional"] = ["OTHER"]
        self.report["checks"]["OTHER"] = {"status": "BLOCKED"}
        with self.assertRaises(ValueError):
            self.review()

    def test_stale_candidate_receipt_and_wrong_subject(self):
        with (self.root / "store.py").open("a") as output:
            output.write("# new build\n")
        with self.assertRaises(ValueError):
            self.review()
        self.report["candidate_sha256"] = hashlib.sha256((self.root / "store.py").read_bytes()).hexdigest()
        with self.assertRaises(ValueError):
            self.review()

    def test_changed_receipt_and_failed_or_unrelated_evidence(self):
        path = self.root / "receipt.json"
        for change in ({"exit_code": 1}, {"requirements": ["OTHER"]}, {"exit_code": False}):
            with self.subTest(change=change):
                receipt = read(ROOT / "examples/order/receipt.json")
                path.write_text(json.dumps(receipt | change))
                with self.assertRaises(ValueError):
                    self.review()
                self.report["checks"]["ORD-001"]["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
                with self.assertRaises(ValueError):
                    self.review()

    def test_ambiguous_plan_unplanned_result_and_external_evidence(self):
        for plan in ({"required": []}, {"required": ["ORD-001", "ORD-001"]},
                     {"required": ["ORD-001"], "optional": ["ORD-001"]}, {"required": ["OTHER"]}):
            with self.subTest(plan=plan), self.assertRaises(ValueError):
                evaluate(plan, self.report, self.root, "store.py")
        outside = self.root.parent / "outside.json"
        (self.root / "receipt.json").rename(outside)
        (self.root / "receipt.json").symlink_to(outside)
        with self.assertRaises(ValueError):
            self.review()
