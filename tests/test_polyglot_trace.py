"""Declaration checks used by non-Python consumers of trace.py."""
from pathlib import Path
import tempfile
import unittest
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from trace import symbol


class PolyglotTrace(unittest.TestCase):
    def verify(self, suffix, source, name, **extra):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / ("sample." + suffix)
            path.write_text(source)
            self.assertEqual(symbol(path.parent, {"path": path.name, "symbol": name, **extra}), path)

    def test_scoped_declarations_and_rename(self):
        for suffix, source, name in (
            ("cs", "namespace App; class A {int Read() => 1;}", "App.A.Read"),
            ("rs", "mod app { struct A; impl A {fn read(&self) {}} }", "app.A.read"),
            ("dart", "class A { int read() => 1; }", "A.read"),
            ("mjs", "export class A { read() { return 1; } }", "A.read"),
            ("js", "export const read = () => true;", "read"),
        ):
            with self.subTest(suffix=suffix):
                self.verify(suffix, source, name)
                with self.assertRaisesRegex(ValueError, "Missing or ambiguous"):
                    self.verify(suffix, source.replace(name.split(".")[-1], "renamed"), name)

    def test_overload_requires_exact_parameter_list(self):
        source = "class A {int Read(int x) => x; string Read(string x) => x;}"
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            self.verify("cs", source, "A.Read")
        self.verify("cs", source, "A.Read", parameters="(int x)")
        with self.assertRaisesRegex(ValueError, "Missing"):
            self.verify("cs", source, "A.Read", parameters="(long x)")

    def test_comments_strings_calls_and_unparseable_input(self):
        with self.assertRaisesRegex(ValueError, "Missing"):
            self.verify("js", "/* function read() {} */ other('read');", "read")
        with self.assertRaisesRegex(ValueError, "parse"):
            self.verify("rs", "fn read( {", "read")

    def test_abstract_headers_are_not_implementations(self):
        for suffix, source in (("cs", "interface A {int Read();}"),
                               ("dart", "abstract class A {int Read();}")):
            with self.subTest(suffix=suffix), self.assertRaisesRegex(ValueError, "Missing"):
                self.verify(suffix, source, "A.Read")

    def test_javascript_execution_and_stale_receipt(self):
        import hashlib
        import json
        import subprocess
        import jsonschema
        from trace import validate

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "spec.md").write_text("The first retry is delayed.")
            (root / "policy.mjs").write_text("export function delay() {return 10;}")
            (root / "check.mjs").write_text(
                "import assert from 'node:assert/strict'; import {delay} from './policy.mjs';"
                "export function check() {assert.ok(delay() > 0);} check();")
            result = subprocess.run(["node", "check.mjs"], cwd=root, check=True)
            test = {"path": "check.mjs", "symbol": "check"}
            row = {"id":"RETRY", "source":"fixture", "acceptance":"positive initial delay",
                   "spec":"spec.md", "contract":"spec.md", "component":"policy", "priority":"critical",
                   "implementation":{"path":"policy.mjs","symbol":"delay"}, "test":test,
                   "status":"PASS", "evidence":"receipt.json"}
            schema = Path(__file__).resolve().parents[1] / "schemas/trace.schema.json"
            jsonschema.validate([row], json.loads(schema.read_text()))
            receipt = {"status":"PASS", "exit_code":result.returncode, "requirements":["RETRY"],
                       "runner":"check.mjs", "executed_tests":[test],
                       "inputs":{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in root.iterdir()},
                       "trace_digests":{"RETRY":hashlib.sha256(json.dumps(row, sort_keys=True,
                            separators=(",",":")).encode()).hexdigest()}}
            (root / "receipt.json").write_text(json.dumps(receipt))
            doc = root / "trace.json"
            doc.write_text(json.dumps([row]))
            self.assertEqual(validate(root, doc), 1)
            (root / "policy.mjs").write_text("export function delay() {return 0;}")
            with self.assertRaisesRegex(ValueError, "stale"):
                validate(root, doc)
            self.assertNotEqual(subprocess.run(["node", "check.mjs"], cwd=root, capture_output=True).returncode, 0)
