import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import init_project as init


class OnboardingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        home = Path(self.temp.name)
        self.source = home / "source"
        self.source.mkdir()
        for name in ("registry", "templates", "scripts", "methodologies", "skills"):
            shutil.copytree(ROOT / name, self.source / name,
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for name in ("VERSION", ".gitignore"):
            shutil.copy2(ROOT / name, self.source / name)
        init.git(self.source, "init")
        init.git(self.source, "add", ".")
        init.git(self.source, "-c", "user.name=Fixture", "-c",
                 "user.email=fixture@example.invalid", "commit", "-m", "fixture")
        self.project = home / "project"
        self.project.mkdir()
        init.git(self.project, "init")
        self.config = self.project / ".engineering/project.json"
        self.checkout = self.project / ".engineering/framework"
        self.agents = self.project / "AGENTS.md"

    def run_install(self, **kw):
        return init.install(self.project, self.source, **kw)

    def test_dry_run_and_initial_install(self):
        plan = self.run_install(mode="dry-run")
        self.assertTrue(plan["clone_required"])
        self.assertFalse(self.agents.exists())
        self.assertFalse(self.checkout.parent.exists())
        self.run_install()
        self.assertEqual(init.sha(self.checkout), init.sha(self.source))
        self.assertEqual(json.loads(self.config.read_text())["profiles"], ["standard-product"])
        self.assertIn(b"without requiring the user", self.agents.read_bytes())
        self.assertIn(b"presentation-authoring", self.agents.read_bytes())
        self.assertIn(b"update_project.py", self.agents.read_bytes())
        self.assertEqual(json.loads((self.checkout.parent / "auto-update.json").read_text()), {"enabled": True})
        self.assertEqual(self.run_install(mode="check")["files_to_write"], [])
        self.assertIn(".engineering/framework", init.git(self.project, "check-ignore", ".engineering/framework"))
        result = init.route(self.checkout, "bug", [], [], project_config=self.config)
        self.assertEqual(result["skill"], "quality-orchestrator")

    def test_preserve_existing_instructions_and_repeat(self):
        old = b"# Existing\r\nDo not change API."
        override = self.project / "AGENTS.override.md"
        self.agents.write_bytes(old)
        override.write_bytes(b"Override instructions\n")
        self.run_install(profiles=["standard-product", "high-security"], flags=["personal_data"])
        before = self.agents.read_bytes()
        self.assertTrue(before.endswith(old))
        self.assertTrue(override.read_bytes().endswith(b"Override instructions\n"))
        config = json.loads(self.config.read_text())
        config["rules"] = [{"id": "PROJ-KEEP", "playbooks": ["bug"], "text": "Preserve old records"}]
        self.config.write_text(json.dumps(config), encoding="utf-8")
        original_config = self.config.read_bytes()
        second = self.run_install()
        self.assertFalse(second["clone_required"])
        self.assertEqual(second["files_to_write"], [])
        self.assertEqual(self.agents.read_bytes(), before)
        self.assertEqual(self.config.read_bytes(), original_config)
        self.assertEqual(init.route(self.checkout, "bug", [], [], project_config=self.config)
                         ["project_rules"][0]["id"], "PROJ-KEEP")
        with self.assertRaises(ValueError):
            self.run_install(profiles=["prototype"])

    def test_missing_checkout_can_be_restored_with_same_pin(self):
        self.run_install()
        shutil.rmtree(self.checkout)
        with self.assertRaises(ValueError):
            self.run_install(mode="check")
        self.run_install()
        self.assertEqual(self.run_install(mode="check")["files_to_write"], [])

    def test_invalid_config_and_conflicting_marker_fail_before_write(self):
        with self.assertRaises(ValueError):
            self.run_install(profiles=["not-a-profile"])
        self.assertFalse(self.checkout.parent.exists())
        self.agents.write_bytes(init.BEGIN + b"\nother content\n" + init.END)
        with self.assertRaises(ValueError):
            self.run_install()
        self.assertFalse(self.checkout.parent.exists())

    def test_existing_unowned_checkout_is_not_overwritten(self):
        self.checkout.mkdir(parents=True)
        (self.checkout / "keep").write_text("mine")
        with self.assertRaises(ValueError):
            self.run_install()
        self.assertEqual((self.checkout / "keep").read_text(), "mine")
        self.assertFalse(self.agents.exists())

    def test_dirty_installed_checkout_and_moved_pin_are_rejected(self):
        self.run_install()
        (self.checkout / "VERSION").write_text("different")
        with self.assertRaises(ValueError):
            self.run_install(mode="check")
        init.git(self.checkout, "checkout", "--", "VERSION")
        lock = self.checkout.parent / "lock.json"
        data = json.loads(lock.read_text())
        data["commit"] = "0" * 40
        lock.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            self.run_install()

    def test_symlink_is_rejected(self):
        other = self.project.parent / "outside"
        other.mkdir()
        try:
            self.checkout.parent.symlink_to(other, target_is_directory=True)
        except OSError:
            self.skipTest("Symlinks not available")
        with self.assertRaises(ValueError):
            self.run_install()
        self.assertEqual(list(other.iterdir()), [])

    def test_write_failure_rolls_back(self):
        self.agents.write_bytes(b"Existing\n")
        actual = init.replace

        def fail(path, data):
            if path == self.agents:
                raise OSError("simulated write failure")
            return actual(path, data)

        with patch.object(init, "replace", side_effect=fail):
            with self.assertRaises(OSError):
                self.run_install()
        self.assertEqual(self.agents.read_bytes(), b"Existing\n")
        self.assertFalse(self.checkout.parent.exists())


if __name__ == "__main__":
    unittest.main()
