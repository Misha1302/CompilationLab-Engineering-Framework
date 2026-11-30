"""Check requirement-to-evidence chains without executing code from the trace document."""
import argparse
import ast
import hashlib
import json
import re
from pathlib import Path
from library import STATUSES, confined, index, read, strings


def file(root, ref):
    path = confined(root, ref)
    if not path.is_file():
        raise ValueError(f"Missing file {ref}")
    return path


def symbol(root, locator):
    path = file(root, locator["path"])
    if path.suffix != ".py":
        from declarations import verify_declaration
        verify_declaration(path, locator)
        return path
    if "parameters" in locator:
        raise ValueError("Python locators use qualified declaration names only")
    parent = ast.parse(path.read_text())
    for part in locator["symbol"].split("."):
        matches = [n for n in parent.body if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == part]
        if len(matches) != 1:
            raise ValueError(f"Missing or ambiguous symbol {locator['symbol']}")
        parent = matches[0]
    return path


def validate(root, doc):
    rows = index(read(doc))
    if not rows:
        raise ValueError("Empty trace")
    for key, row in rows.items():
        for field in ("source", "acceptance", "spec", "contract", "component", "priority", "implementation", "test"):
            if not row.get(field):
                raise ValueError(f"{key}: missing {field}")
        status = row["status"]
        if status not in STATUSES:
            raise ValueError(f"{key}: invalid status")
        inputs = [file(root, row["spec"]), file(root, row["contract"]),
                  symbol(root, row["implementation"]), symbol(root, row["test"])]
        if status == "PASS":
            receipt = read(file(root, row["evidence"]))
            if receipt["status"] != "PASS" or type(receipt["exit_code"]) is not int or receipt["exit_code"] != 0 or key not in strings(receipt["requirements"], "requirements"):
                raise ValueError(f"{key}: unsuccessful or unrelated receipt")
            canonical = json.dumps(row, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
            if receipt.get("trace_digests", {}).get(key) != hashlib.sha256(canonical).hexdigest():
                raise ValueError(f"{key}: criterion or locator differs from the recorded run")
            runner = file(root, receipt["runner"])
            inputs.append(runner)
            if row["test"] not in receipt.get("executed_tests", []):
                raise ValueError(f"{key}: test symbol was not recorded as executed")
            required = {path.relative_to(root.resolve()).as_posix() for path in inputs}
            if not isinstance(receipt["inputs"], dict) or required - receipt["inputs"].keys():
                raise ValueError(f"{key}: receipt omits required inputs")
            for name, digest in receipt["inputs"].items():
                path = file(root, name)
                if not re.fullmatch("[a-f0-9]{64}", digest) or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                    raise ValueError(f"{key}: stale or missing input digest for {path.name}")
        elif not row.get("reason"):
            raise ValueError(f"{key}: explain {status}")
    return len(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("trace", type=Path)
    args = parser.parse_args()
    print("requirements:", validate(args.root.resolve(), args.trace))
