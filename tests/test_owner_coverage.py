import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/owner_coverage.py"


class OwnerCoverageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.registry = self.root / "registry/requirements.json"
        self.registry.parent.mkdir()
        self.target = self.root / "criterion.md"
        self.target.touch()
        self.rows = [
            {"id": f"OWN-{n:03}", "section": n, "origin": "OWNER_REQUIREMENT",
             "statement": "Требование", "targets": ["criterion.md"], "verification": "Проверить результат."}
            for n in range(1, 43)
        ]
        self.rows[40]["targets"].append("OWNER-COVERAGE.md")
        self.rows.append(dict(self.rows[-1], id="OWN-042-OPEN", origin="OPEN_QUESTION",
                              statement="Переносим ли результат?"))
        self.save_registry()

    def save_registry(self):
        self.registry.write_text(json.dumps(self.rows), encoding="utf-8")

    def invoke(self, *args):
        return subprocess.run([sys.executable, SCRIPT, "--root", self.root, *args],
                              capture_output=True, text=True)

    def test_check_detects_registry_drift_without_changing_report(self):
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = self.root / "OWNER-COVERAGE.md"
        original = report.read_text(encoding="utf-8")
        self.assertIn("Переносим ли результат?", original.split("## Открытые вопросы")[1])
        self.assertEqual(self.invoke("--check").returncode, 0)
        self.rows[0]["verification"] = "Новое наблюдение."
        self.save_registry()
        result = self.invoke("--check")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("OWNER-COVERAGE.md", result.stderr)
        self.assertEqual(report.read_text(encoding="utf-8"), original)

    def test_missing_target_identifies_requirement(self):
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.target.unlink()
        result = self.invoke("--check")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("OWN-001", result.stderr)
        self.assertIn("criterion.md", result.stderr)
