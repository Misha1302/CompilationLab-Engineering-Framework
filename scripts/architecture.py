"""Opt-in architecture inventory checks and advisory source/Compose scanner.

No subprocesses, network, resource discovery on live hosts, or resource mutation.
A PASS concerns only the supplied snapshot and approved predicate, not release.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone, timedelta
from hashlib import sha256
from html import escape
import json
import math
import os
from pathlib import Path
import re
import sys

from library import parse_json

KINDS = {"service", "database", "worker", "queue", "poller", "volume", "process", "other"}
LIVES = {"permanent", "temporary", "replica", "archive", "unknown"}
BASES = {"declared", "observed", "synthetic"}
COVERAGE = {"COMPLETE", "PARTIAL", "UNAVAILABLE"}
ALLOC = {"shared", "per_entity", "per_job", "dedicated", "unknown"}
SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
MAX_INPUT = 8 * 1024 * 1024
MAX_FILES = 1000
MAX_SOURCE = 512 * 1024
SOURCE_SUFFIX = {".cs", ".py", ".js", ".jsx", ".ts", ".tsx", ".go", ".rs", ".java", ".kt", ".dart", ".sql", ".sh"}
SKIP = {"node_modules", "vendor", "target", "dist", "build", "bin", "obj", "__pycache__", "venv"}
PATTERNS = {
    "periodic_trigger": re.compile(r"\b(?:PeriodicTimer|setInterval|scheduleAtFixedRate|time\.sleep|Task\.Delay)\s*\("),
    "database_creation": re.compile(r"\b(?:CREATE\s+DATABASE|create_database\s*\()", re.I),
    "worker_or_container_creation": re.compile(r"\b(?:ThreadPoolExecutor\s*\(|ProcessPoolExecutor\s*\(|docker\s+run\b|new\s+Worker\s*\()"),
}


def need(condition, message):
    if not condition:
        raise ValueError(message)


def object_fields(value, required, optional=()):
    need(isinstance(value, dict) and set(required) <= value.keys()
         and value.keys() <= set(required) | set(optional), "Invalid object fields")


def name(value):
    need(isinstance(value, str) and SAFE_NAME.fullmatch(value), "Invalid identifier")
    return value


def text(value):
    need(isinstance(value, str) and 0 < len(value) <= 500 and value.strip()
         and not any(ord(ch) < 32 for ch in value), "Expected bounded nonempty text")
    return value


def number(value):
    need(type(value) in (int, float) and math.isfinite(value) and value >= 0,
         "Expected nonnegative finite number")
    return value


def integer(value, minimum=0):
    need(type(value) is int and minimum <= value <= 10**12, "Invalid integer")
    return value


def instant(value):
    need(isinstance(value, str), "Expected timestamp with timezone")
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("Invalid timestamp") from None
    need(result.tzinfo is not None, "Timestamp requires timezone")
    return result.astimezone(timezone.utc)


def load(path):
    with path.open("rb") as stream:
        raw = stream.read(MAX_INPUT + 1)
    need(len(raw) <= MAX_INPUT, "Input exceeds size limit")
    return parse_json(raw), sha256(raw).hexdigest()


def unique_rows(rows):
    need(isinstance(rows, list), "Expected an array")
    result = {}
    for row in rows:
        need(isinstance(row, dict), "Expected row object")
        key = name(row.get("id"))
        need(key not in result, "Duplicate row ID")
        result[key] = row
    return result


def snapshot(data):
    object_fields(data, ("schema", "revision", "environment", "scope", "basis",
                         "observed_at", "coverage", "resources", "metrics"))
    need(type(data["schema"]) is int and data["schema"] == 1, "Unknown snapshot schema")
    for key in ("revision", "environment", "scope"):
        name(data[key])
    need(data["basis"] in BASES, "Unknown inventory basis")
    instant(data["observed_at"])
    coverage = data["coverage"]
    need(isinstance(coverage, dict) and set(coverage) <= KINDS
         and all(value in COVERAGE for value in coverage.values()), "Invalid coverage")
    for row in unique_rows(data["resources"]).values():
        object_fields(row, ("id", "kind", "lifetime", "count", "allocation", "source"),
                      ("owner", "purpose", "expires_at"))
        need(row["kind"] in KINDS and row["lifetime"] in LIVES and row["allocation"] in ALLOC,
             "Invalid resource classification")
        integer(row["count"], 1)
        text(row["source"])
        for key in ("owner", "purpose"):
            if row.get(key) is not None:
                text(row[key])
        if row.get("expires_at") is not None:
            instant(row["expires_at"])
        need(coverage.get(row["kind"]) in {"COMPLETE", "PARTIAL"},
             "Resource requires declared complete or partial coverage")
    for row in unique_rows(data["metrics"]).values():
        object_fields(row, ("id", "value", "unit", "source"))
        number(row["value"])
        text(row["unit"])
        text(row["source"])
    return data


def policy(data):
    object_fields(data, ("schema", "environment", "scope", "basis", "max_age_hours", "rules"))
    need(type(data["schema"]) is int and data["schema"] == 1, "Unknown policy schema")
    name(data["environment"])
    name(data["scope"])
    need(data["basis"] in BASES, "Unknown policy basis")
    need(0 < number(data["max_age_hours"]) <= 87600, "Invalid age bound")
    rules = unique_rows(data["rules"])
    need(bool(rules), "Empty policy")
    common = ("id", "type", "required", "owner", "reason")
    for rule in rules.values():
        kind = rule.get("type")
        need(kind in {"count", "growth", "metric", "lifecycle"}, "Unknown rule type")
        extra = {"count": ("kind", "lifetime", "max"),
                 "growth": ("kind", "lifetime", "max_delta"),
                 "metric": ("metric", "unit", "max"),
                 "lifecycle": ("kind",)}[kind]
        object_fields(rule, common + extra)
        need(type(rule["required"]) is bool, "Invalid required flag")
        text(rule["owner"])
        text(rule["reason"])
        if kind in {"count", "growth", "lifecycle"}:
            need(rule["kind"] in KINDS, "Unknown resource kind")
        if kind in {"count", "growth"}:
            need(rule["lifetime"] in LIVES | {"all"}, "Unknown lifetime")
            integer(rule["max" if kind == "count" else "max_delta"])
        if kind == "metric":
            name(rule["metric"])
            text(rule["unit"])
            number(rule["max"])
    return data


def count(data, kind, life="all"):
    rows = [r for r in data["resources"] if r["kind"] == kind]
    known = sum(r["count"] for r in rows if life == "all" or r["lifetime"] == life)
    complete = data["coverage"].get(kind) == "COMPLETE"
    if life not in {"all", "unknown"}:
        complete = complete and not any(r["lifetime"] == "unknown" for r in rows)
    return known if complete else None


def audit(plan, baseline, current, *, now):
    """Pure check; no implicit approval, live evidence, or artifact authentication."""
    plan, baseline, current = policy(plan), snapshot(baseline), snapshot(current)
    for key in ("environment", "scope", "basis"):
        need(plan[key] == baseline[key] == current[key], "Incomparable policy/snapshots")
    observed, previous = instant(current["observed_at"]), instant(baseline["observed_at"])
    need(now.tzinfo is not None and previous <= observed <= now, "Invalid observation chronology")
    stale = now - observed > timedelta(hours=plan["max_age_hours"])
    base_rows, rows = unique_rows(baseline["resources"]), unique_rows(current["resources"])
    metrics = unique_rows(current["metrics"])
    hints = []
    for ident, row in sorted(rows.items()):
        if ident not in base_rows:
            hints.append(dict(id=ident, signal="new_resource", source=row["source"]))
        elif any(base_rows[ident].get(k) != row.get(k) for k in
                 ("kind", "lifetime", "count", "allocation", "owner", "purpose")):
            hints.append(dict(id=ident, signal="changed_resource", source=row["source"]))
        if row["allocation"] == "per_entity":
            hints.append(dict(id=ident, signal="review_entity_coupling", source=row["source"]))
        if row["kind"] == "poller":
            hints.append(dict(id=ident, signal="review_trigger_alternatives", source=row["source"]))
        if row["lifetime"] == "temporary" and (
                not row.get("owner") or not row.get("purpose") or not row.get("expires_at")
                or instant(row["expires_at"]) <= now):
            hints.append(dict(id=ident, signal="review_temporary_lifecycle", source=row["source"]))
    for ident in sorted(base_rows.keys() - rows.keys()):
        old = base_rows[ident]
        signal = ("absent_from_complete_snapshot" if current["coverage"].get(old["kind"]) == "COMPLETE"
                  else "not_observed_in_incomplete_snapshot")
        hints.append(dict(id=ident, signal=signal, source=old["source"]))
    checks = []
    for rule in plan["rules"]:
        typ = rule["type"]
        actual = expected = None
        sources = []
        if typ in {"count", "growth"}:
            actual = count(current, rule["kind"], rule["lifetime"])
            sources = [r["source"] for r in current["resources"] if r["kind"] == rule["kind"]]
            expected = rule["max" if typ == "count" else "max_delta"]
            if typ == "growth":
                before = count(baseline, rule["kind"], rule["lifetime"])
                actual = None if actual is None or before is None else actual - before
                sources += [r["source"] for r in baseline["resources"] if r["kind"] == rule["kind"]]
        elif typ == "metric":
            measure = metrics.get(rule["metric"])
            expected = rule["max"]
            if measure and measure["unit"] == rule["unit"]:
                actual, sources = measure["value"], [measure["source"]]
        else:
            kind = rule["kind"]
            expected = 0
            if count(current, kind, "temporary") is not None:
                temporary = [r for r in current["resources"]
                             if r["kind"] == kind and r["lifetime"] == "temporary"]
                sources = [r["source"] for r in temporary]
                actual = sum(r["count"] for r in temporary if not r.get("owner") or not r.get("purpose")
                             or not r.get("expires_at") or instant(r["expires_at"]) <= now)
        status = ("INSUFFICIENT_EVIDENCE" if stale or actual is None else
                  "PASS" if actual <= expected else "FAIL")
        checks.append(dict(id=rule["id"], type=typ, required=rule["required"], owner=rule["owner"],
                           reason=rule["reason"], status=status, actual=actual, maximum=expected,
                           sources=sorted(set(sources)), stale=stale))
    required = [r for r in checks if r["required"]]
    result = "HOLD" if any(r["status"] != "PASS" for r in required) else (
        "PREDICATES_PASS" if required else "NO_REQUIRED_RULES")
    return dict(schema=1, revision=current["revision"], baseline_revision=baseline["revision"],
                environment=current["environment"], scope=current["scope"], basis=current["basis"],
                observed_at=current["observed_at"], evaluated_at=now.isoformat(),
                freshness="STALE" if stale else "WITHIN_BOUND", result=result,
                limits="Inventory predicates only; not production approval or source authenticity.",
                coverage={k: current["coverage"].get(k, "UNAVAILABLE") for k in sorted(KINDS)},
                totals={k: count(current, k) for k in sorted(KINDS)}, checks=checks, signals=hints)


def source_files(root, paths):
    """Do not follow symlinks or traverse excluded directories."""
    seen = set()
    for item in paths:
        relative = Path(item)
        need(not relative.is_absolute() and ".." not in relative.parts, "Scan path must be relative")
        start = root / relative
        chain = [root.joinpath(*relative.parts[:i]) for i in range(1, len(relative.parts) + 1)]
        need(not any(p.is_symlink() for p in chain), "Symlink scan path refused")
        need(start.exists() and start.resolve().is_relative_to(root), "Scan path not found or outside root")
        if any(part.startswith(".") or part in SKIP for part in relative.parts):
            raise ValueError("Scan path excluded")
        if start.is_file():
            if start not in seen and start.suffix.lower() in SOURCE_SUFFIX:
                seen.add(start)
                yield start
            continue
        need(start.is_dir(), "Unsupported scan path")
        for folder, dirs, files in os.walk(start, followlinks=False):
            folder = Path(folder)
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in SKIP
                             and not (folder / d).is_symlink())
            for file in sorted(files):
                path = folder / file
                if (not file.startswith(".") and path.suffix.lower() in SOURCE_SUFFIX
                        and not path.is_symlink() and path.is_file() and path not in seen):
                    seen.add(path)
                    yield path


def scan(root, paths, compose, revision):
    """Heuristic hints only. Normalized Compose input is a declaration, not runtime."""
    name(revision)
    root = root.resolve(strict=True)
    signals, inspected = [], []
    skipped = 0
    truncated = False
    for index, file in enumerate(source_files(root, paths)):
        if index >= MAX_FILES:
            truncated = True
            break
        try:
            with file.open("rb") as stream:
                raw = stream.read(MAX_SOURCE + 1)
            if len(raw) > MAX_SOURCE:
                skipped += 1
                continue
            body = raw.decode("utf-8")
        except (OSError, UnicodeError):
            skipped += 1
            continue
        relative = file.relative_to(root).as_posix()
        inspected.append(dict(path=relative, sha256=sha256(raw).hexdigest()))
        for n, line in enumerate(body.splitlines(), 1):
            for category, pattern in PATTERNS.items():
                if pattern.search(line):
                    signals.append(dict(path=relative, line=n, signal=category))
    declared = None
    if compose is not None:
        data, digest = load(compose)
        need(isinstance(data, dict) and isinstance(data.get("services"), dict)
             and isinstance(data.get("volumes", {}), dict), "Expected normalized Compose JSON")
        services = []
        for key, value in sorted(data["services"].items()):
            name(key)
            need(isinstance(value, dict), "Invalid Compose service")
            deploy = value.get("deploy", {})
            need(isinstance(deploy, dict), "Invalid Compose deploy section")
            replicas = integer(deploy.get("replicas", value.get("scale", 1)))
            dependencies = value.get("depends_on", {})
            need(isinstance(dependencies, (dict, list)), "Invalid Compose dependencies")
            depends = sorted(name(x) for x in dependencies)
            services.append(dict(id=key, declared_replicas=replicas, depends_on=depends))
        declared = dict(input_sha256=digest, services=services,
                        volumes=sorted(name(x) for x in data.get("volumes", {})),
                        basis="declared", limits="Profiles, overrides, and actual runtime may differ.")
    return dict(schema=1, revision=revision, basis="advisory", scanned=inspected,
                source_coverage="SELECTED_PATHS_ONLY" if paths else "NOT_SCANNED",
                skipped=skipped, truncated=truncated, signals=signals, compose=declared,
                limits="Heuristic locations, not confirmed defects; excluded files and runtime are not assessed.")


def html_report(report):
    """Static, escaped local view. No scripts or external resources."""
    def e(value):
        return escape("Unknown" if value is None else str(value), quote=True)

    def table(headers, rows):
        return ("<table><thead><tr>" + "".join("<th>" + e(h) + "</th>" for h in headers)
                + "</tr></thead><tbody>" + "".join("<tr>" + "".join("<td>" + e(v) + "</td>"
                for v in row) + "</tr>" for row in rows) + "</tbody></table>")

    body = "<h1>Architecture Health — scoped inventory</h1><p>" + e(report["limits"]) + "</p>"
    body += "<p>" + e(report.get("result")) + " · " + e(report["revision"]) + " · " + e(report["basis"]) + "</p>"
    body += "<p>Scope: " + e(report["scope"]) + " · Environment: " + e(report["environment"]) + "</p>"
    body += "<p>Observed: " + e(report["observed_at"]) + " · " + e(report["freshness"]) + "</p>"
    body += "<h2>Resources</h2>" + table(["Kind", "Count", "Coverage"],
        [(k, v, report["coverage"][k]) for k, v in report["totals"].items()])
    body += "<h2>Predicates</h2>" + table(["ID", "Status", "Actual", "Maximum", "Required", "Source"],
        [(r["id"], r["status"], r["actual"], r["maximum"], r["required"], ", ".join(r["sources"]))
         for r in report["checks"]])
    body += "<h2>Review signals</h2>" + table(["ID", "Signal", "Source"],
        [(r["id"], r["signal"], r["source"]) for r in report["signals"]])
    return ("<!doctype html><html lang='en'><meta charset='utf-8'><meta name='viewport' "
            "content='width=device-width,initial-scale=1'><title>Architecture Health</title>"
            "<style>body{font:16px system-ui;margin:2rem auto;max-width:76rem;padding:0 1rem}"
            "table{border-collapse:collapse;width:100%;margin-bottom:2rem}"
            "td,th{border:1px solid #bbb;padding:.5rem;text-align:left;overflow-wrap:anywhere}"
            "th{background:#eee;color:#222}h2{margin-top:2rem}</style><body>" + body + "</body></html>\n")


def emit(report, output):
    data = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if output:
        with output.open("x", encoding="utf-8") as stream:
            stream.write(data)
    else:
        print(data, end="")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    scanner = sub.add_parser("scan")
    scanner.add_argument("--root", type=Path, default=Path("."))
    scanner.add_argument("--scan-path", action="append", default=[])
    scanner.add_argument("--compose-json", type=Path)
    scanner.add_argument("--revision", required=True)
    checker = sub.add_parser("check")
    for key in ("policy", "baseline", "current"):
        checker.add_argument("--" + key, type=Path, required=True)
    checker.add_argument("--enforce", action="store_true")
    checker.add_argument("--expected-policy-sha256")
    checker.add_argument("--expected-baseline-sha256")
    checker.add_argument("--expected-revision")
    checker.add_argument("--html", type=Path)
    for command in (scanner, checker):
        command.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "scan":
            need(args.scan_path or args.compose_json, "Select a source path or Compose input")
            result = scan(args.root, args.scan_path, args.compose_json, args.revision)
            emit(result, args.output)
            return 0
        plan, policy_hash = load(args.policy)
        before, baseline_hash = load(args.baseline)
        after, current_hash = load(args.current)
        if args.enforce:
            need(args.expected_policy_sha256 == policy_hash, "Expected policy digest mismatch or missing")
            need(args.expected_baseline_sha256 == baseline_hash, "Expected baseline digest mismatch or missing")
            need(args.expected_revision and args.expected_revision == after.get("revision"),
                 "Expected candidate revision mismatch or missing")
        result = audit(plan, before, after, now=datetime.now(timezone.utc))
        result.update(policy_sha256=policy_hash, baseline_sha256=baseline_hash,
                      current_sha256=current_hash, enforcement=args.enforce)
        if args.enforce:
            need(result["result"] != "NO_REQUIRED_RULES", "Enforcement needs required rules")
        # Never overwrite the three input files, even via alternate paths.
        inputs = {p.resolve() for p in (args.policy, args.baseline, args.current)}
        outputs = [p.resolve() for p in (args.output, args.html) if p]
        need(not inputs.intersection(outputs) and len(outputs) == len(set(outputs)),
             "Output collides with input or another output")
        need(not any(p.exists() or p.is_symlink() for p in (args.output, args.html) if p),
             "Output already exists; choose a fresh report path")
        if args.html:
            with args.html.open("x", encoding="utf-8") as stream:
                stream.write(html_report(result))
        emit(result, args.output)
        return 1 if args.enforce and result["result"] == "HOLD" else 0
    except (OSError, ValueError, TypeError, AttributeError, OverflowError) as error:
        # Keep raw JSON/configuration or local absolute paths out of public logs.
        print("architecture: invalid/unavailable input or output (" + type(error).__name__ + ")", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
