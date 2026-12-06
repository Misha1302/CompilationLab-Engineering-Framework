"""Experimental, opt-in phase gate. Trust roots must come from outside the author workspace."""
import argparse
from hashlib import file_digest, sha256
import json
from pathlib import Path, PurePosixPath
import re
import sys
from library import confined, parse_json, strings, STATUSES

STAGES = tuple(f"G{i}" for i in range(7))
STATES = ("DRAFT", "DRAFT", "DRAFT", "CANDIDATE", "VERIFIED", "ACCEPTED", "VALIDATED")
MINIMUM = {
    "G0": {"outcome-contract": "SELF_REVIEW"},
    "G1": {"semantics": "INDEPENDENT", "evidence": "INDEPENDENT"},
    "G2": {"concept": "INDEPENDENT"},
    "G3": {"implementation": "SELF_REVIEW"},
    "G4": {"technical": "AUTOMATED", "cold-read": "INDEPENDENT", "claims": "INDEPENDENT"},
    "G5": {"acceptance": "OWNER", "release-authorization": "OWNER"},
    "G6": {"real-world-outcome": "AUDIENCE"},
}
MODES = {"SELF_REVIEW", "AUTOMATED", "INDEPENDENT", "OWNER", "AUDIENCE"}
GENRES = {"presentation", "interface", "research", "text", "engineering"}
HEX = re.compile(r"[0-9a-f]{64}")
IDENT = re.compile(r"[a-z][a-z0-9-]{0,80}")

def require(ok, message):
    if not ok:
        raise ValueError(message)

def obj(value, keys, label):
    require(isinstance(value, dict) and set(value) == set(keys), f"{label}: invalid fields")
    return value

def nonempty(value, label):
    require(isinstance(value, str) and bool(value.strip()) and value == value.strip(), f"{label}: expected nonempty string")
    return value

def hash_value(value, label):
    require(isinstance(value, str) and HEX.fullmatch(value), f"{label}: invalid digest")
    return value

def pinned(path, expected, label):
    hash_value(expected, label)
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == expected, f"{label}: differs from protected digest")
    return parse_json(raw)

def safe_path(root, value):
    nonempty(value, "path")
    p = PurePosixPath(value)
    require(not p.is_absolute() and p.as_posix() == value and ".." not in p.parts
            and value != "." and "\\" not in value, f"invalid relative path: {value}")
    return confined(root, value)

def digest(root, value):
    p = safe_path(root, value)
    require(p.is_file() and p.stat().st_size > 0, f"missing/empty artifact: {value}")
    with p.open("rb") as f:
        return file_digest(f, "sha256").hexdigest()

def actor(value):
    obj(value, ("principal", "session"), "actor")
    return tuple(nonempty(value[k], k) for k in ("principal", "session"))

def validate_plan(plan, root):
    obj(plan, ("schema", "work_id", "level", "genre", "authors", "stages"), "plan")
    require(type(plan["schema"]) is int and plan["schema"] == 1, "unsupported plan schema")
    nonempty(plan["work_id"], "work_id")
    require(plan["level"] in {"L2", "L3"} and plan["genre"] in GENRES, "unknown level or genre")
    require(isinstance(plan["authors"], list) and plan["authors"], "authors required")
    authors = [actor(a) for a in plan["authors"]]
    require(len(set(authors)) == len(authors), "duplicate author")
    obj(plan["stages"], STAGES, "stages")
    all_checks, all_artifacts = set(), set()
    for stage in STAGES:
        block = obj(plan["stages"][stage], ("artifacts", "checks"), stage)
        artifacts = strings(block["artifacts"], stage + " artifacts")
        require(bool(artifacts), f"{stage}: no frozen artifacts")
        paths = {safe_path(root, p) for p in artifacts}
        require(len(paths) == len(artifacts) and not paths & all_artifacts, f"{stage}: duplicate frozen artifact")
        all_artifacts.update(paths)
        checks = block["checks"]
        require(isinstance(checks, dict) and checks, f"{stage}: checks required")
        mandatory = dict(MINIMUM[stage])
        if stage == "G4" and plan["genre"] in {"presentation", "interface"}:
            mandatory["visual"] = "INDEPENDENT"
        if stage == "G4" and plan["level"] == "L3":
            mandatory["critical-risk"] = "INDEPENDENT"
        for key, mode in mandatory.items():
            require(key in checks and isinstance(checks[key], dict) and checks[key].get("mode") == mode,
                    f"{stage}: mandatory {key}/{mode} missing")
        for key, spec in checks.items():
            require(IDENT.fullmatch(key) and key not in all_checks, f"invalid or repeated check {key}")
            all_checks.add(key)
            obj(spec, ("mode", "criterion"), key)
            require(spec["mode"] in MODES, f"{key}: unknown mode")
            nonempty(spec["criterion"], key + " criterion")
    return authors, all_checks, all_artifacts

def check_receipt(root, *, key, stage, entry, spec, work_id, plan_hash, approved, authors, inputs, frozen, metadata):
    obj(entry, ("receipt", "sha256"), key + " entry")
    h = hash_value(entry["sha256"], key)
    if approved.get(key) != h:
        return "receipt not approved by trusted coordinator"
    p = safe_path(root, entry["receipt"])
    require(p not in frozen and p not in metadata, "receipt overlaps artifact or control metadata")
    raw = p.read_bytes()
    if sha256(raw).hexdigest() != h:
        return "receipt digest mismatch"
    rec = parse_json(raw)
    obj(rec, ("schema", "work_id", "stage", "check", "plan_sha256", "status", "mode", "reviewer",
              "context", "observation", "inputs", "evidence"), key + " receipt")
    if type(rec["schema"]) is not int or rec["schema"] != 1 or (rec["work_id"], rec["stage"], rec["check"], rec["plan_sha256"]) != (work_id, stage, key, plan_hash):
        return "receipt identity/plan mismatch"
    require(rec["status"] in STATUSES, f"{key}: unknown status")
    nonempty(rec["observation"], key + " observation")
    if rec["status"] != "PASS":
        return rec["status"] + ": " + rec["observation"]
    if rec["mode"] != spec["mode"]:
        return "wrong verification mode"
    principal, session = actor(rec["reviewer"])
    if rec["mode"] in {"INDEPENDENT", "AUDIENCE", "AUTOMATED"} and any(principal == a or session == s for a,s in authors):
        return "reviewer conflicts with author principal/session"
    if rec["mode"] == "SELF_REVIEW" and (principal, session) not in authors:
        return "self-review not attributed to declared author"
    if rec["context"] not in {"BLIND", "REVIEW"} or key == "cold-read" and rec["context"] != "BLIND":
        return "wrong reviewer context"
    if rec["inputs"] != inputs:
        return "stale or incomplete frozen inputs"
    evidence = rec["evidence"]
    require(isinstance(evidence, dict) and evidence, f"{key}: evidence required")
    for path, expected in evidence.items():
        hash_value(expected, key + " evidence")
        require(safe_path(root, path) not in metadata and safe_path(root, path) != p,
                "control metadata/receipt is not evidence")
        if digest(root, path) != expected:
            return "evidence digest mismatch"
    return None

def evaluate(root, plan_path, report_path, approvals_path, target, approved_plan_sha256, approved_receipts_sha256):
    root = root.resolve()
    require(target in STAGES, "unknown target gate")
    plan = pinned(plan_path, approved_plan_sha256, "plan")
    approvals = pinned(approvals_path, approved_receipts_sha256, "approvals")
    authors, keys, frozen = validate_plan(plan, root)
    metadata = {p.resolve() for p in (plan_path, report_path, approvals_path)}
    require(len(metadata) == 3 and not frozen & metadata, "control files overlap frozen artifacts")
    report = parse_json(report_path.read_bytes())
    obj(report, ("schema", "work_id", "checks", "open_blockers"), "report")
    obj(approvals, ("schema", "work_id", "plan_sha256", "receipts", "open_blockers"), "approvals")
    for doc in (report, approvals):
        require(type(doc["schema"]) is int and doc["schema"] == 1 and doc["work_id"] == plan["work_id"], "control identity mismatch")
    require(approvals["plan_sha256"] == approved_plan_sha256, "approvals refer to another plan")
    checks, approved = report["checks"], approvals["receipts"]
    require(isinstance(checks, dict) and isinstance(approved, dict) and not (set(checks) | set(approved)) - keys, "unknown check")
    for h in approved.values():
        hash_value(h, "approved receipt")
    blockers = sorted(strings(report["open_blockers"], "open_blockers") |
                      strings(approvals["open_blockers"], "trusted open_blockers"))
    # Fail closed on any declared blocker. No average score can outweigh a required check.
    if blockers:
        return {"pass": False, "last_passed": None, "state": "DRAFT", "target": target, "reasons": blockers}
    inputs = {}
    last = None
    for stage in STAGES[:STAGES.index(target)+1]:
        block = plan["stages"][stage]
        reasons = []
        for path in block["artifacts"]:
            try:
                inputs[path] = digest(root, path)
            except (OSError, ValueError) as e:
                reasons.append(str(e))
        if not reasons:
            for key, spec in block["checks"].items():
                if key not in checks:
                    reasons.append(f"{key}: NOT_RUN")
                    continue
                try:
                    error = check_receipt(root, key=key, stage=stage, entry=checks[key], spec=spec,
                                          work_id=plan["work_id"], plan_hash=approved_plan_sha256,
                                          approved=approved, authors=authors, inputs=inputs, frozen=frozen, metadata=metadata)
                except (OSError, ValueError, TypeError, KeyError) as e:
                    error = str(e)
                if error:
                    reasons.append(f"{key}: {error}")
        if reasons:
            return {"pass": False, "last_passed": last, "state": STATES[STAGES.index(last)] if last else "DRAFT",
                    "target": target, "failed_gate": stage, "reasons": reasons}
        last = stage
    return {"pass": True, "last_passed": last, "state": STATES[STAGES.index(last)], "target": target, "reasons": []}

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--plan", type=Path, required=True)
    p.add_argument("--report", type=Path, required=True)
    p.add_argument("--approvals", type=Path, required=True)
    p.add_argument("--target", choices=STAGES, required=True)
    p.add_argument("--approved-plan-sha256", required=True, help="digest from protected coordinator, never derive from candidate")
    p.add_argument("--approved-receipts-sha256", required=True, help="digest from protected coordinator, never derive from candidate")
    a = p.parse_args()
    try:
        result = evaluate(a.root, a.plan, a.report, a.approvals, a.target, a.approved_plan_sha256, a.approved_receipts_sha256)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as e:
        print(json.dumps({"pass": False, "error": str(e)}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(not result["pass"])

if __name__ == "__main__":
    sys.exit(main())
