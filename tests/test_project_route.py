"""Consumer-side checks using the project's configured CLI from an unrelated checkout."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]


class ConsumerRouteTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.project = Path(folder.name)
        self.path = self.project / "project settings.json"
        self.example = json.loads((ROOT / "templates/project.json").read_text())

    def command(self, playbook, config, *args):
        self.path.write_text(json.dumps(config))
        return subprocess.run([sys.executable, str(ROOT / "scripts/route.py"), playbook,
                               "--project-config", self.path.name, *args], cwd=self.project,
                              text=True, capture_output=True)

    def test_working_example_and_extra_requirements(self):
        schema = json.loads((ROOT / "schemas/project.schema.json").read_text())
        Draft202012Validator.check_schema(schema)
        Draft202012Validator(schema).validate(self.example)
        base = self.command("bug", self.example)
        self.assertEqual(base.returncode, 0, base.stderr)
        profile = json.loads(base.stdout)
        self.assertEqual([r["id"] for r in profile["project_rules"]], ["PROJ-RETRY"])
        self.assertIn("M06", profile["project_required"])
        extra = self.command("release", self.example, "--profile", "high-security", "--flag", "personal_data")
        self.assertEqual(extra.returncode, 0, extra.stderr)
        augmented = json.loads(extra.stdout)
        self.assertTrue(set(augmented["project_required"]) >= set(profile["project_required"]) | {"M11"})
        self.assertEqual(augmented["project_rules"], [])
        self.assertEqual(augmented["framework_version"], (ROOT / "VERSION").read_text().strip())

    def test_bad_config_never_emits_route(self):
        variants = [{"framework_version":"0.0.0"}, {"profiles":[]}, {"flags":"personal_data"},
                    {"flags":["unknown"]}, {"profiles":["unknown"]}, {"profiles":None},
                    {"rules":[self.example["rules"][0]] * 2}, {"allow_skip":["M09"]}]
        for invalid in variants:
            with self.subTest(invalid=invalid):
                result = self.command("bug", self.example | invalid)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")

    def test_even_inactive_rules_are_validated(self):
        for invalid in [{"playbooks":["retired-playbook"]}, {"id":"M09"}, {"text":"  "}, {"playbooks":[]}]:
            with self.subTest(invalid=invalid):
                data = copy.deepcopy(self.example)
                data["rules"][1].update(invalid)
                result = self.command("bug", data)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")

    def test_minimal_config_and_legacy_route(self):
        minimal = {key:self.example[key] for key in ("framework_version", "profiles")}
        current = json.loads(self.command("feature", minimal).stdout)
        original = subprocess.check_output([sys.executable, str(ROOT/"scripts/route.py"), "feature",
                                            "--profile", "prototype"], cwd=self.project, text=True)
        legacy = json.loads(original)
        self.assertEqual({key:current[key] for key in legacy}, legacy)
        self.assertNotIn("project_rules", legacy)
