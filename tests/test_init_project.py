import json
import re
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import init_project as init
import update_project as updater


class OnboardingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        home = Path(self.temp.name)
        self.source = home / "source"
        self.source.mkdir()
        for name in ("registry", "templates", "scripts", "methodologies", "skills", "foundations"):
            shutil.copytree(ROOT / name, self.source / name,
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for name in ("VERSION", ".gitignore"):
            shutil.copy2(ROOT / name, self.source / name)
        init.git(self.source, "init")
        init.git(self.source, "add", ".")
        init.git(self.source, "-c", "user.name=Fixture", "-c",
                 "user.email=fixture@example.invalid", "commit", "-m", "fixture")
        init.git(self.source, "branch", "-M", "main")
        self.project = home / "project"
        self.project.mkdir()
        init.git(self.project, "init")
        self.config = self.project / ".engineering/project.json"
        self.checkout = self.project / ".engineering/framework"
        self.agents = self.project / "AGENTS.md"

    def run_install(self, **kw):
        return init.install(self.project, self.source, **kw)

    def test_native_install_check_repair_and_local_edits(self):
        old = b"# Local instructions\r\n"
        (self.project / "CLAUDE.md").write_bytes(old)
        plan = self.run_install(clients=["all"], mode="dry-run")
        self.assertFalse((self.project / ".agents").exists())
        self.assertEqual(len(plan["skills"]), 10)
        self.run_install(clients=["all"])
        self.assertTrue((self.project / "CLAUDE.md").read_bytes().endswith(old))
        self.assertIn("@AGENTS.md", (self.project / "GEMINI.md").read_text())
        self.assertEqual(self.run_install(mode="check")["files_to_write"], [])
        for folder in (".agents", ".claude"):
            files = list((self.project / folder / "skills").glob("*/SKILL.md"))
            self.assertEqual(len(files), 10)
            self.assertFalse(any(f.is_symlink() for f in files))
        skill = self.project / ".agents/skills/contract-review/SKILL.md"
        skill.unlink()
        with self.assertRaises(ValueError):
            self.run_install(mode="check")
        self.run_install()
        skill.write_text("local")
        for mode in ("check", "apply"):
            with self.assertRaises(ValueError):
                self.run_install(mode=mode)
        self.assertEqual(skill.read_text(), "local")

    def test_shared_clients_and_conflict_before_writes(self):
        conflict = self.project / ".agents/skills/security-orchestrator"
        conflict.mkdir(parents=True)
        (conflict / "SKILL.md").write_text("private")
        with self.assertRaises(ValueError):
            self.run_install(clients=["codex", "opencode"])
        self.assertFalse(self.agents.exists())
        self.assertFalse(self.checkout.parent.exists())

    def test_native_write_failure_restores_instructions_and_directories(self):
        self.agents.write_bytes(b"keep")
        original = init.replace

        def fail_on_skill(path, data):
            if path.name == "SKILL.md":
                raise OSError("no space")
            original(path, data)

        with patch.object(init, "replace", side_effect=fail_on_skill):
            with self.assertRaises(OSError):
                self.run_install(clients=["all"])
        self.assertEqual(self.agents.read_bytes(), b"keep")
        for name in (".agents", ".claude", "CLAUDE.md", "GEMINI.md", ".engineering"):
            self.assertFalse((self.project / name).exists())

    def test_one_directory_for_shared_clients_and_valid_links(self):
        self.run_install(clients=["opencode"])
        self.run_install(clients=["codex"])
        self.assertEqual(self.run_install(mode="check")["clients"], ["codex", "opencode"])
        self.assertFalse((self.project / "CLAUDE.md").exists())
        self.assertFalse((self.project / "GEMINI.md").exists())
        paths = list((self.project / ".agents/skills").glob("*/SKILL.md"))
        self.assertEqual(len(paths), 10)
        for path in paths:
            for link in re.findall(r"\]\((\.\./[^)]+)\)", path.read_text()):
                target = (path.parent / link).resolve(strict=True)
                self.assertTrue(target.is_relative_to(self.checkout))

    def test_native_update_refreshes_both_clients(self):
        self.run_install(clients=["codex", "claude"])
        skill = Path("skills/contract-review/SKILL.md")
        with (self.source / skill).open("a") as out:
            out.write("\nNew instruction\n")
        init.git(self.source, "-c", "user.name=Test", "-c", "user.email=t@example.org",
                 "commit", "-am", "change")
        updater.update(self.project, remote=str(self.source))
        for folder in (".agents", ".claude"):
            self.assertIn("New instruction", (self.project / folder / skill).read_text())
        self.run_install(mode="check")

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
        self.assertIn(b"foundations/software-design.md", self.agents.read_bytes())
        self.assertTrue((self.checkout / "foundations/software-design.md").is_file())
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

    def commit_source(self):
        init.git(self.source, "add", "-A")
        init.git(self.source, "-c", "user.name=Fixture", "-c",
                 "user.email=fixture@example.invalid", "commit", "-m", "update")
        return init.sha(self.source)

    def test_auto_update_preserves_links_local_rules_and_instructions(self):
        self.agents.write_bytes(b"Local instructions\n")
        override = self.project / "AGENTS.override.md"
        override.write_bytes(b"Local override\n")
        self.run_install(profiles=["standard-product", "high-security"])
        old = init.sha(self.checkout)
        data = json.loads(self.config.read_text())
        data["rules"] = [{"id": "PROJ-KEEP", "playbooks": ["bug"], "text": "Preserve old records"}]
        self.config.write_text(json.dumps(data))
        config_before = self.config.read_bytes()
        skill = Path("skills/presentation-authoring/SKILL.md")
        for folder in (".agents/skills", ".claude/skills"):
            base = self.project / folder
            base.mkdir(parents=True)
            (base / "presentation-authoring").symlink_to(self.checkout / skill.parent,
                                                         target_is_directory=True)
        (self.source / skill).write_text((self.source / skill).read_text() + "\nNew skill content.\n")
        template = self.source / "templates/agent-bootstrap.md"
        template.write_text(template.read_text().replace("Apply this automatically", "Apply this automatically and consistently"))
        new = self.commit_source()
        result = updater.update(self.project, remote=str(self.source))
        self.assertEqual((result["status"], result["before"], result["commit"]), ("updated", old, new))
        self.assertEqual(init.sha(self.checkout), new)
        self.assertEqual(self.config.read_bytes(), config_before)
        self.assertTrue(self.agents.read_bytes().endswith(b"Local instructions\n"))
        self.assertTrue(override.read_bytes().endswith(b"Local override\n"))
        for folder in (".agents/skills", ".claude/skills"):
            self.assertIn("New skill content.", (self.project / folder / "presentation-authoring/SKILL.md").read_text())
        self.assertEqual(updater.update(self.project, remote=str(self.source))["status"], "current")
        self.assertEqual(init.install(self.project, self.checkout, mode="check")["files_to_write"], [])

    def test_legacy_install_enable_and_disable(self):
        template = self.source / "templates/agent-bootstrap.md"
        latest = template.read_bytes()
        template.write_bytes(latest.replace(b"update_project.py", b"legacy-updater"))
        self.commit_source()
        self.run_install()
        (self.checkout.parent / "auto-update.json").unlink()
        template.write_bytes(latest)
        new = self.commit_source()
        self.assertEqual(updater.update(self.project, remote=str(self.source))["status"], "disabled")
        self.assertEqual(updater.update(self.project, "enable", str(self.source))["commit"], new)
        self.assertTrue(updater.policy(self.project))
        self.assertIn(b"update_project.py", self.agents.read_bytes())
        self.assertEqual(updater.update(self.project, "disable")["status"], "disabled")
        self.assertFalse(updater.policy(self.project))
        self.assertEqual(updater.update(self.project, remote=str(self.source))["status"], "disabled")

    def test_update_offline_and_incompatible_major_keep_pin(self):
        self.run_install()
        old = init.sha(self.checkout)
        lock = self.checkout.parent / "lock.json"
        before = lock.read_bytes()
        self.assertEqual(updater.update(self.project, remote=str(self.project / "missing"))["status"], "offline")
        version = self.source / "VERSION"
        major = int(version.read_text().split(".")[0])
        version.write_text(f"{major + 1}.0.0\n")
        self.commit_source()
        with self.assertRaisesRegex(ValueError, "Incompatible"):
            updater.update(self.project, remote=str(self.source))
        self.assertEqual(init.sha(self.checkout), old)
        self.assertEqual(lock.read_bytes(), before)
        self.assertFalse((self.checkout.parent / ".update-lock").exists())

    def test_update_compatible_minor_migrates_config(self):
        self.run_install()
        version = self.source / "VERSION"
        major, minor, _ = map(int, version.read_text().strip().split("."))
        new_version = f"{major}.{minor + 1}.0"
        version.write_text(new_version + "\n")
        new = self.commit_source()
        result = updater.update(self.project, remote=str(self.source))
        self.assertEqual(result["commit"], new)
        self.assertEqual(json.loads(self.config.read_text())["framework_version"], new_version)
        self.assertEqual(json.loads(self.config.read_text())["profiles"], ["standard-product"])

    def test_update_rollback_after_postcheck_failure(self):
        self.run_install()
        old = init.sha(self.checkout)
        lock = self.checkout.parent / "lock.json"
        before = {p: p.read_bytes() for p in (lock, self.config, self.agents)}
        template = self.source / "templates/agent-bootstrap.md"
        template.write_text(template.read_text().replace("Apply this automatically", "Apply this carefully"))
        self.commit_source()
        with patch.object(updater, "run_candidate_check", side_effect=ValueError("post-check failure")):
            with self.assertRaisesRegex(ValueError, "post-check failure"):
                updater.update(self.project, remote=str(self.source))
        self.assertEqual(init.sha(self.checkout), old)
        for path, data in before.items():
            self.assertEqual(path.read_bytes(), data)
        self.assertFalse((self.checkout.parent / ".update-lock").exists())

    def test_update_rejects_dirty_checkout_and_modified_managed_block(self):
        self.run_install()
        old = init.sha(self.checkout)
        (self.checkout / "VERSION").write_text("dirty")
        with self.assertRaises(ValueError):
            updater.update(self.project, remote=str(self.source))
        init.git(self.checkout, "checkout", "--", "VERSION")
        self.agents.write_bytes(self.agents.read_bytes().replace(b"Apply this automatically", b"Changed locally"))
        with self.assertRaises(ValueError):
            updater.update(self.project, remote=str(self.source))
        self.assertEqual(init.sha(self.checkout), old)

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
