"""Compare CI receipts against a separately approved release plan and candidate."""
import argparse
from hashlib import file_digest, sha256
from pathlib import Path
import sys

from library import STATUSES, confined, parse_json, read, strings


def digest(path):
    if not path.is_file() or path.stat().st_size == 0:
        raise ValueError(f"Missing or empty artifact: {path.name}")
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def evaluate(plan, report, root, candidate):
    required = strings(plan["required"], "required")
    optional = strings(plan.get("optional", []), "optional")
    if not required or required & optional:
        raise ValueError("Expected nonempty required IDs distinct from optional IDs")
    candidate_hash = digest(confined(root, candidate))
    if candidate_hash != report["candidate_sha256"]:
        raise ValueError("Report and candidate differ")
    reasons = sorted(strings(report["open_blockers"], "open_blockers"))
    checks = report["checks"]
    if not isinstance(checks, dict) or checks.keys() - (required | optional):
        raise ValueError("Unexpected results outside the plan")
    for key in sorted(required | checks.keys()):
        if key not in checks:
            reasons.append(f"{key}: NOT_RUN")
            continue
        check = checks[key]
        status = check["status"]
        if status not in STATUSES:
            raise ValueError(f"{key}: unknown status")
        if status != "PASS":
            if not isinstance(check.get("reason"), str) or not check["reason"].strip():
                raise ValueError(f"{key}: missing reason for {status}")
            if key in required:
                reasons.append(f"{key}: {status}")
            continue
        receipt_path = confined(root, check["receipt"])
        raw = receipt_path.read_bytes()
        if sha256(raw).hexdigest() != check["sha256"]:
            raise ValueError(f"{key}: receipt digest mismatch")
        receipt = parse_json(raw)
        if (receipt["status"] != "PASS" or type(receipt["exit_code"]) is not int
                or receipt["exit_code"] != 0 or key not in strings(receipt["requirements"], "requirements")
                or receipt["inputs"][candidate] != candidate_hash):
            raise ValueError(f"{key}: receipt does not confirm the check and candidate")
    return reasons


def load_plan(path, approved_digest):
    raw = path.read_bytes()
    if approved_digest is not None and sha256(raw).hexdigest() != approved_digest:
        raise ValueError("Release plan differs from the independently approved digest")
    return parse_json(raw)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("report", type=Path, help="receipt and candidate paths are relative to this file")
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--approved-plan-sha256", help="expected digest from the protected release policy")
    args = parser.parse_args()
    try:
        reasons = evaluate(load_plan(args.plan, args.approved_plan_sha256), read(args.report), args.report.resolve().parent, args.candidate)
    except (OSError, TypeError, ValueError, KeyError, RuntimeError) as error:
        print(f"INVALID: {error}", file=sys.stderr)
        return 2
    print("\n".join(reasons) if reasons else "PASS")
    return int(bool(reasons))


if __name__ == "__main__":
    sys.exit(main())
