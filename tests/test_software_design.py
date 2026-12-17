from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from route import route


class SoftwareDesignTests(unittest.TestCase):
    def test_design_guidance_reaches_code_routes(self):
        for book in ("architecture", "new-product", "feature", "bug", "modernize", "unknown-error"):
            with self.subTest(book=book):
                plan = route(ROOT, book, ["prototype"], [])
                self.assertIn("foundations/software-design.md", " ".join(plan["steps"]))
                skill = ROOT / "skills" / plan["skill"] / "SKILL.md"
                self.assertIn("foundations/software-design.md", skill.read_text())
                self.assertNotIn("outcome_quality", plan)

    def test_unrelated_routes_stay_small(self):
        for book in ("business-idea", "competitors", "presentation"):
            plan = route(ROOT, book, ["standard-product"], [])
            self.assertNotIn("software-design.md", " ".join(plan["steps"]))
