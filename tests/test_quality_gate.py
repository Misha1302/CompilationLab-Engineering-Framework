"""Regression cases for the experimental outcome gate; all approvals here are synthetic."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from quality_gate import evaluate, MINIMUM, STAGES

def dump(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")
    return sha256(path.read_bytes()).hexdigest()

def digest(path):
    return sha256(path.read_bytes()).hexdigest()

class QualityGate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.plan = {"schema": 1, "work_id": "test", "level": "L2", "genre": "presentation",
                     "authors": [{"principal": "writer", "session": "author-session"}], "stages": {}}
        self.report = {"schema": 1, "work_id": "test", "checks": {}, "open_blockers": []}
        self.approvals = {"schema": 1, "work_id": "test", "receipts": {}, "open_blockers": []}
        self.receipts = {}
        for stage in STAGES:
            artifact = stage + ".md"
            (self.root / artifact).write_text("frozen " + stage)
            checks = dict(MINIMUM[stage])
            if stage == "G4":
                checks["visual"] = "INDEPENDENT"
            self.plan["stages"][stage] = {"artifacts": [artifact], "checks": {
                key: {"mode": mode, "criterion": "Observe concrete outcome for " + key}
                for key, mode in checks.items()}}
        self.plan_path = self.root / "plan.json"
        self.plan_hash = dump(self.plan_path, self.plan)
        self.approvals["plan_sha256"] = self.plan_hash
        cumulative = {}
        for stage in STAGES:
            for path in self.plan["stages"][stage]["artifacts"]:
                cumulative[path] = digest(self.root / path)
            for key, spec in self.plan["stages"][stage]["checks"].items():
                mode = spec["mode"]
                reviewer = {"principal": "reviewer-" + key, "session": "review-session-" + key}
                if mode == "SELF_REVIEW":
                    reviewer = deepcopy(self.plan["authors"][0])
                evidence = key + ".txt"
                (self.root / evidence).write_text("synthetic observation for " + key)
                rec = {"schema": 1, "work_id": "test", "stage": stage, "check": key,
                       "plan_sha256": self.plan_hash, "status": "PASS", "mode": mode, "reviewer": reviewer,
                       "context": "BLIND" if key == "cold-read" else "REVIEW",
                       "observation": "Synthetic observation", "inputs": dict(cumulative),
                       "evidence": {evidence: digest(self.root / evidence)}}
                self.receipts[key] = rec
                self.save_receipt(key)
        self.report_path = self.root / "report.json"
        self.approvals_path = self.root / "approvals.json"

    def save_receipt(self, key):
        p = self.root / (key + ".json")
        h = dump(p, self.receipts[key])
        self.report["checks"][key] = {"receipt": p.name, "sha256": h}
        self.approvals["receipts"][key] = h

    def run_gate(self, target="G5", plan_hash=None, approval_hash=None):
        dump(self.report_path, self.report)
        approved = dump(self.approvals_path, self.approvals)
        return evaluate(self.root, self.plan_path, self.report_path, self.approvals_path,
                        target, plan_hash or self.plan_hash, approval_hash or approved)

    def test_complete_candidate_and_acceptance(self):
        self.assertEqual(self.run_gate("G3")["state"], "CANDIDATE")
        self.assertEqual(self.run_gate("G4")["state"], "VERIFIED")
        self.assertEqual(self.run_gate()["state"], "ACCEPTED")
        self.assertEqual(self.run_gate("G6")["state"], "VALIDATED")

    def test_missing_early_gate_blocks_later(self):
        del self.report["checks"]["concept"]
        result = self.run_gate()
        self.assertFalse(result["pass"])
        self.assertEqual(result["last_passed"], "G1")

    def test_independent_reviewer_not_author_even_if_approved(self):
        self.receipts["cold-read"]["reviewer"] = deepcopy(self.plan["authors"][0])
        self.save_receipt("cold-read")
        self.assertFalse(self.run_gate("G4")["pass"])

    def test_same_session_not_independent(self):
        self.receipts["semantics"]["reviewer"]["session"] = "author-session"
        self.save_receipt("semantics")
        self.assertFalse(self.run_gate("G1")["pass"])

    def test_self_review_does_not_replace_cold_read(self):
        self.receipts["cold-read"]["mode"] = "SELF_REVIEW"
        self.save_receipt("cold-read")
        self.assertFalse(self.run_gate("G4")["pass"])

    def test_cold_read_must_be_blind(self):
        self.receipts["cold-read"]["context"] = "REVIEW"
        self.save_receipt("cold-read")
        self.assertFalse(self.run_gate("G4")["pass"])

    def test_untrusted_receipt_even_if_report_hash_matches(self):
        self.receipts["semantics"]["observation"] = "rewritten after approval"
        p = self.root / "semantics.json"
        h = dump(p, self.receipts["semantics"])
        self.report["checks"]["semantics"]["sha256"] = h
        self.assertFalse(self.run_gate("G1")["pass"])

    def test_plan_and_approval_digest_mandatory(self):
        for kwargs in ({"plan_hash": "0"*64}, {"approval_hash": "0"*64}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.run_gate(**kwargs)

    def test_changed_early_input_invalidates_all_later(self):
        (self.root / "G1.md").write_text("changed semantics")
        result = self.run_gate("G5")
        self.assertFalse(result["pass"])
        self.assertEqual(result["last_passed"], "G0")

    def test_changed_candidate_invalidates_final_receipts(self):
        (self.root / "G3.md").write_text("new candidate")
        self.assertFalse(self.run_gate("G5")["pass"])

    def test_changed_evidence(self):
        (self.root / "visual.txt").write_text("not reviewed")
        self.assertFalse(self.run_gate("G4")["pass"])

    def test_missing_visual_criterion_rejected_even_with_new_pin(self):
        del self.plan["stages"]["G4"]["checks"]["visual"]
        self.plan_hash = dump(self.plan_path, self.plan)
        self.approvals["plan_sha256"] = self.plan_hash
        with self.assertRaises(ValueError):
            self.run_gate("G4")

    def test_no_owner_permission_no_acceptance(self):
        del self.report["checks"]["release-authorization"]
        result = self.run_gate()
        self.assertEqual(result["state"], "VERIFIED")
        self.assertFalse(result["pass"])

    def test_no_audience_validation_without_real_participant_receipt(self):
        del self.report["checks"]["real-world-outcome"]
        self.assertTrue(self.run_gate()["pass"])
        result = self.run_gate("G6")
        self.assertEqual(result["state"], "ACCEPTED")
        self.assertFalse(result["pass"])

    def test_failure_noncompensatory(self):
        self.receipts["visual"]["status"] = "FAIL"
        self.save_receipt("visual")
        self.assertFalse(self.run_gate("G4")["pass"])

    def test_declared_blocker(self):
        self.report["open_blockers"] = ["critical problem"]
        self.assertFalse(self.run_gate()["pass"])

    def test_trusted_blocker_cannot_be_erased_by_author(self):
        self.approvals["open_blockers"] = ["critical problem"]
        self.report["open_blockers"] = []
        self.assertFalse(self.run_gate()["pass"])

    def test_scope_escape(self):
        self.plan["stages"]["G3"]["artifacts"] = ["../outside"]
        self.plan_hash = dump(self.plan_path, self.plan)
        self.approvals["plan_sha256"] = self.plan_hash
        with self.assertRaises(ValueError):
            self.run_gate("G4")

    def test_omitted_input_is_not_proof(self):
        del self.receipts["visual"]["inputs"]["G3.md"]
        self.save_receipt("visual")
        self.assertFalse(self.run_gate("G4")["pass"])

    def test_unknown_check_rejected(self):
        self.report["checks"]["invented"] = {"receipt": "whatever", "sha256": "0"*64}
        with self.assertRaises(ValueError):
            self.run_gate()

    def guarded(self, action):
        dump(self.report_path, self.report)
        approved = dump(self.approvals_path, self.approvals)
        return subprocess.run([sys.executable, str(ROOT/"scripts/quality_step.py"),
            "--root",str(self.root),"--plan",str(self.plan_path),"--report",str(self.report_path),
            "--approvals",str(self.approvals_path),"--approved-plan-sha256",self.plan_hash,
            "--approved-receipts-sha256",approved,"--action",action,"--",
            sys.executable,"-c","from pathlib import Path; Path('side-effect').write_text('executed')"],
            capture_output=True,text=True)
    def test_guard_does_not_execute_full_implementation_after_failed_concept(self):
        del self.report["checks"]["concept"]
        self.assertEqual(self.guarded("implement").returncode,1)
        self.assertFalse((self.root/"side-effect").exists())
    def test_guard_executes_approved_next_step(self):
        self.assertEqual(self.guarded("implement").returncode,0)
        self.assertEqual((self.root/"side-effect").read_text(),"executed")
    def test_guard_does_not_release_without_permission(self):
        del self.report["checks"]["release-authorization"]
        self.assertEqual(self.guarded("release").returncode,1)
        self.assertFalse((self.root/"side-effect").exists())

    def test_future_stage_not_needed_for_draft(self):
        del self.report["checks"]["visual"]
        (self.root / "G3.md").unlink()
        self.assertTrue(self.run_gate("G2")["pass"])

if __name__ == "__main__":
    unittest.main()
