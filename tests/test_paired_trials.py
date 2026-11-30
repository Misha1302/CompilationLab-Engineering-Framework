import importlib.util
import json
import subprocess
import sys
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

PATH = Path(__file__).resolve().parents[1] / "research/verification/paired.py"
spec = importlib.util.spec_from_file_location("paired_trials", PATH)
paired = importlib.util.module_from_spec(spec)
spec.loader.exec_module(paired)


class PairedTrials(unittest.TestCase):
    def pair(self, index):
        without = dict(milliseconds=1000, charge_micros=5, missed_defects=1, retries=1)
        return {"unit": str(index), "without": without, "with": dict(without, milliseconds=1000 + index)}

    def test_exact_median_interval_requires_complete_independent_pairs(self):
        rows = [self.pair(i) for i in range(10)]
        self.assertEqual(paired.estimate(rows)["milliseconds"]["median_ci_95"], paired.INSUFFICIENT)
        self.assertEqual(paired.estimate(rows[:5], True)["milliseconds"]["median_ci_95"], paired.INSUFFICIENT)
        self.assertEqual(paired.estimate(rows, True)["milliseconds"]["median_ci_95"], [1, 8])
        rows[0]["with"]["milliseconds"] = None
        result = paired.estimate(rows, True)["milliseconds"]
        self.assertEqual((result["missing_pairs"], result["median_ci_95"]), (1, paired.INSUFFICIENT))
        self.assertEqual(result["complete_pair_totals"]["without"], 9000)

    def test_duplicate_unit_missing_arm_and_negative_counts_rejected(self):
        row = self.pair(1)
        with self.assertRaises(ValueError):
            paired.estimate([row, row])
        with self.assertRaises(KeyError):
            paired.estimate([{"unit": "one", "with": row["with"]}])
        row["with"]["retries"] = -1
        with self.assertRaises(ValueError):
            paired.estimate([row])

    def test_budget_reserves_both_arms_all_attempts_and_rejects_bad_caps(self):
        plan = dict(pairs=3, attempts_per_arm=2, enforced_max_micros_per_attempt=10, remaining_micros=120)
        self.assertTrue(paired.budget(plan)["fits_declared_caps"])
        self.assertFalse(paired.budget(dict(plan, remaining_micros=119))["fits_declared_caps"])
        for bad in (False, None, -1, 0, 0.9):
            with self.assertRaises(ValueError):
                paired.budget(dict(plan, enforced_max_micros_per_attempt=bad))

    def test_preflight_returns_nonzero_when_no_safe_budget_is_available(self):
        plan = dict(pairs=1, attempts_per_arm=2, enforced_max_micros_per_attempt=3)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "plan.json"
            for remaining, expected in ((12, 0), (11, 1), (None, 2)):
                path.write_text(json.dumps(dict(plan, remaining_micros=remaining)))
                checked = subprocess.run([sys.executable, str(PATH), "--budget", str(path)], capture_output=True)
                self.assertEqual(checked.returncode, expected)

    def test_stored_series_recomputed_offline(self):
        skills = paired.skills()
        self.assertEqual(skills["observed"]["with"]["core_correct"], 72)
        self.assertEqual(skills["observed"]["without"]["positive_correct"], 8)
        self.assertEqual(skills["paired"]["milliseconds"]["median_paired_difference"], 1995)
        self.assertIsNone(skills["paired"]["charge_micros"]["complete_pair_totals"])
        self.assertEqual(paired.sql()["replayed_checks"]["with"], {"passed": 12, "checks": 12})

    def test_duplicate_skill_answer_and_edited_sql_card_rejected(self):
        original = paired.read
        def tampered(path):
            data = original(path)
            if path.name == "matched-runs.json":
                answers = data["core"][0]["answers"]
                answers[0] = answers[1]
            if path.name == "blind-case.json":
                data["arms"]["arm-1"]["scorecard"]["tenant_isolation"] = False
            return data
        with patch.object(paired, "read", tampered):
            with self.assertRaisesRegex(ValueError, "scored answer"):
                paired.skills()
            with self.assertRaisesRegex(ValueError, "scorecard"):
                paired.sql()


if __name__ == "__main__":
    unittest.main()
