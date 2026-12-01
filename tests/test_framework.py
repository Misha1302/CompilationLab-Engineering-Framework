import json
from datetime import date
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
from library import dependencies, read
from link_skills import install
from route import route
from trace import validate
from waiver import evaluate


class FrameworkTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.project = self.tmp/"order"
        shutil.copytree(ROOT/"examples/order", self.project)
        self.doc = self.project/"trace.json"

    def mutate_row(self, change):
        rows = read(self.doc)
        change(rows[0])
        self.doc.write_text(json.dumps(rows))
        with self.assertRaises(ValueError):
            validate(self.project,self.doc)

    def test_trace_accepts_executed_example(self):
        self.assertEqual(validate(self.project,self.doc),1)

    def test_trace_rejects_changed_claim(self):
        self.mutate_row(lambda row:row.update(acceptance="Unrelated outcome"))

    def test_trace_rejects_substituted_existing_symbol(self):
        self.mutate_row(lambda row:row["test"].update(symbol="Confirmation.setUp"))

    def test_trace_rejects_path_escape(self):
        self.mutate_row(lambda row:row.update(spec="../external.md"))

    def test_trace_rejects_stale_runner_and_source(self):
        for name in ["run.py","store.py"]:
            path=self.project/name
            original=path.read_bytes()
            path.write_bytes(original+b"\n")
            with self.assertRaises(ValueError):
                validate(self.project,self.doc)
            path.write_bytes(original)

    def test_receipt_requires_id_array_and_every_declared_input(self):
        path = self.project / "receipt.json"
        original = read(path)
        for malformed in ("OTHER-ORD-001", {"ORD-001": True}, ["ORD-001", "ORD-001"]):
            path.write_text(json.dumps(original | {"requirements": malformed}))
            with self.assertRaises(ValueError):
                validate(self.project, self.doc)
        (self.project / "fixture.sql").write_text("SELECT 1")
        original["inputs"]["fixture.sql"] = "0" * 64
        path.write_text(json.dumps(original))
        with self.assertRaisesRegex(ValueError, "stale"):
            validate(self.project, self.doc)

    def test_detects_real_regression(self):
        path=self.project/"store.py"
        original=path.read_text()
        effect='connection.execute("INSERT INTO notifications(order_id) VALUES(?)", (ident,))'
        self.assertIn(effect,original)
        path.write_text(original.replace(effect,"pass"))
        result=subprocess.run([sys.executable,"-m","unittest","test_store.Confirmation.test_required_effect"],cwd=self.project,capture_output=True)
        self.assertNotEqual(result.returncode,0)
        self.assertIn(b"DatabaseError not raised",result.stderr)

    def test_install_conflict_is_atomic(self):
        base=self.project/".agents/skills"
        base.mkdir(parents=True)
        (base/"quality-orchestrator").mkdir()
        with self.assertRaises(ValueError):
            install(self.project,["contract-review","quality-orchestrator"],True)
        self.assertFalse((base/"contract-review").exists())

    def test_install_preview_and_repeat(self):
        self.assertEqual(len(install(self.project,["contract-review"])),1)
        self.assertFalse((self.project/".agents").exists())
        install(self.project,["contract-review"],True)
        self.assertEqual(install(self.project,["contract-review"],True),{})
        self.assertTrue((self.project/".agents/skills/contract-review/SKILL.md").is_file())

    def test_presentation_skill_install(self):
        name = "presentation-authoring"
        self.assertEqual(len(install(self.project, [name])), 1)
        install(self.project, [name], True)
        linked = self.project / ".agents/skills" / name / "SKILL.md"
        self.assertEqual(linked.read_text(), (ROOT / "skills" / name / "SKILL.md").read_text())
        self.assertEqual(install(self.project, [name], True), {})

    def test_native_skill_discovery_filesystem_check(self):
        name = "presentation-authoring"
        for client, folder in (("codex", ".agents"), ("claude", ".claude")):
            with self.assertRaises(ValueError):
                install(self.project, [name], client=client, check=True)
            self.assertFalse((self.project / folder).exists())
            install(self.project, [name], True, client=client)
            self.assertEqual(install(self.project, [name], client=client, check=True), {})
            self.assertEqual(
                (self.project / folder / "skills" / name / "SKILL.md").resolve(),
                ROOT / "skills" / name / "SKILL.md",
            )
            link = self.project / folder / "skills" / name
            link.unlink()
            link.mkdir()
            with self.assertRaises(ValueError):
                install(self.project, [name], client=client, check=True)

    def test_cycles_and_unknown_dependency(self):
        for refs in [{"one":{"dependencies":["two"]}},{"one":{"dependencies":["one"]}}]:
            with self.assertRaises(ValueError):
                dependencies(refs,["one"])

    def test_profile_overlay_and_conditional_rule(self):
        route_one=route(ROOT,"feature",["prototype"],[])
        route_two=route(ROOT,"feature",["prototype","high-security"],["personal_data"])
        self.assertNotIn("M11",route_one["project_required"])
        self.assertIn("M11",route_two["project_required"])
        self.assertEqual(route_two["skill"],"engineering-orchestrator")

    def test_expired_waiver(self):
        data=read(ROOT/"templates/waiver.json")
        with self.assertRaises(ValueError):
            evaluate(data,date(2026,11,30))
        data["status"]="approved"
        self.assertEqual(evaluate(data,date(2026,11,30)),"VALID_RECORD")
        with self.assertRaises(ValueError):
            evaluate(data,date(2026,12,1))

    def test_local_markdown_fragments(self):
        from urllib.parse import quote
        from check import check

        framework = self.tmp / "framework"
        shutil.copytree(ROOT, framework, ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__"))
        page = framework / "anchor-fixture.md"
        phrase = "постоянные-настройки-проекта"
        page.write_text(
            "## Постоянные настройки проекта\n"
            "~~~~text\n## Пример\n[пример](#фрагмент-в-примере)\n~~~\n## Скрыто\n~~~~\n"
            "```md\n## Пример\n```\n"
            "## Пример\n## Пример\n"
            "[повтор](#пример-1)\n"
        )
        links = framework / "anchor-links.md"
        links.write_text(f"[настройки](anchor-fixture.md#{quote(phrase)})\n")
        check(framework)
        for dest in ["#опечатка", "anchor-fixture.md#пример-2", "anchor-fixture.md#скрыто"]:
            with self.subTest(dest=dest):
                links.write_text(f"[переход]({dest})\n")
                with self.assertRaisesRegex(ValueError, "anchor-links.md.*" + dest):
                    check(framework)

    def test_skill_rejects_substituted_and_missing_method_links(self):
        from check import check

        framework = self.tmp / "framework"
        shutil.copytree(ROOT, framework, ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__"))
        skill = framework / "skills/contract-review/SKILL.md"
        original = skill.read_text()
        link = "[M04](../../methodologies/M04.md)"
        self.assertIn(link, original)
        for replacement in ["[M04](../../methodologies/M05.md)", "M04"]:
            with self.subTest(replacement=replacement):
                skill.write_text(original.replace(link, replacement))
                with self.assertRaisesRegex(ValueError, "contract-review.*M04"):
                    check(framework)

    def test_public_catalog_minimum(self):
        from check import V1_CORE, check_core
        baseline = {name:{k:{} for k in keys} for name, keys in V1_CORE.items()}
        baseline["requirements"]={f"OWN-{n:03}":{"section":n,"origin":"OWNER_REQUIREMENT"} for n in range(1,43)}
        check_core(baseline)
        for family, key in [("profiles","mission-critical"),("playbooks","modernize"),("requirements","OWN-042")]:
            data={k:dict(v) for k,v in baseline.items()}
            del data[family][key]
            with self.assertRaises(ValueError):
                check_core(data)
