"""Shared paths and registry loaders for the engineering framework."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATUSES = {"PASS", "FAIL", "NOT_RUN", "BLOCKED", "FLAKY", "NOT_APPLICABLE", "INSUFFICIENT_EVIDENCE"}
ORIGINS = {"OWNER_REQUIREMENT", "OWNER_PREFERENCE", "OWNER_HYPOTHESIS", "PROJECT_SPECIFIC",
           "ENGINEERING_STANDARD", "AGENT_PROPOSAL", "OPEN_QUESTION"}


def parse_json(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Repeated JSON key {key}")
            result[key] = value
        return result
    return json.loads(raw, object_pairs_hook=unique)


def read(path):
    return parse_json(path.read_bytes())


def strings(items, label):
    if not isinstance(items, list) or any(not isinstance(s, str) or not s.strip() for s in items):
        raise ValueError(f"{label}: expected a list of nonempty strings")
    if len(set(items)) != len(items):
        raise ValueError(f"{label}: duplicate entry")
    return set(items)


def records(root, pattern):
    return [row for p in sorted((root / "registry").glob(pattern)) for row in read(p)]


def index(rows):
    keyed = {}
    for row in rows:
        if row["id"] in keyed:
            raise ValueError(f"Duplicate ID {row['id']}")
        keyed[row["id"]] = row
    return keyed


def confined(root, name):
    path = (root / name).resolve()
    if Path(name).is_absolute() or not path.is_relative_to(root.resolve()):
        raise ValueError(f"Path outside repository: {name}")
    return path


def dependencies(methods, ids):
    ordered, active = [], set()
    def visit(key):
        if key in active:
            raise ValueError(f"Cyclic dependency at {key}")
        if key in ordered:
            return
        if key not in methods:
            raise ValueError(f"Unknown method {key}")
        active.add(key)
        for dep in methods[key]["dependencies"]:
            visit(dep)
        active.remove(key)
        ordered.append(key)
    for key in ids:
        visit(key)
    return ordered
