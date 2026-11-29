"""Generate a receipt only after successful execution of the fixed example test target."""
import argparse
import hashlib
import json
import unittest
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
p = argparse.ArgumentParser(description=__doc__)
p.add_argument("--receipt", type=Path, required=True)
args = p.parse_args()
class ObservedResult(unittest.TextTestResult):
    def startTest(self, test):
        super().startTest(test)
        observed.append({"path": "test_store.py", "symbol": test.id().removeprefix("test_store.")})


observed = []
suite = unittest.defaultTestLoader.loadTestsFromName("test_store")
result = unittest.TextTestRunner(verbosity=2, resultclass=ObservedResult).run(suite)
if not result.wasSuccessful() or result.skipped or result.expectedFailures:
    sys.exit(1)
rows = json.loads((ROOT / "trace.json").read_text())
if len(rows) != 1 or rows[0]["id"] != "ORD-001" or rows[0]["test"] not in observed:
    sys.exit("Unbound criterion or test locator")
digests = {r["id"]: hashlib.sha256(json.dumps(r, sort_keys=True, ensure_ascii=False,
            separators=(",", ":")).encode()).hexdigest() for r in rows}
files = ["spec.md", "contract.md", "store.py", "test_store.py", "run.py"]
data = {"requirements": ["ORD-001"], "status": "PASS", "exit_code": 0, "runner":"run.py", "trace_digests": digests, "executed_tests": observed,
        "target": "test_store", "command": "python examples/order/run.py --receipt examples/order/receipt.json",
        "inputs": {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest() for f in files}}
args.receipt.write_text(json.dumps(data, indent=2)+"\n")
