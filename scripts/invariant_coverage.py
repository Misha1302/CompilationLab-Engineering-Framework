"""Check declared global invariants against protected PR and release plans."""
import argparse
from pathlib import Path
import sys

from library import read, strings


def nonempty(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: expected nonempty text")


def required(plan, label):
    mandatory = strings(plan["required"], label + ".required")
    optional = strings(plan.get("optional", []), label + ".optional")
    if mandatory & optional:
        raise ValueError(f"{label}: required and optional overlap")
    return mandatory


def validate(inventory, pr_plan, release_plan):
    nonempty(inventory["scope"], "scope")
    rows = inventory["invariants"]
    if not isinstance(rows, list):
        raise ValueError("invariants must be a list")
    if not rows:
        nonempty(inventory.get("not_applicable_reason"), "not_applicable_reason")
    elif "not_applicable_reason" in inventory:
        raise ValueError("not_applicable_reason conflicts with declared invariants")
    pr_required = required(pr_plan, "PR plan")
    release_required = required(release_plan, "release plan")
    strings([row["id"] for row in rows], "invariant IDs")
    for row in rows:
        key = row["id"]
        for field in ("owner", "statement", "boundary"):
            nonempty(row[field], f"{key}.{field}")
        if row["kind"] not in ("safety", "transition", "liveness", "recovery"):
            raise ValueError(f"{key}: unknown kind")
        if row["kind"] in ("liveness", "recovery"):
            for field in ("assumptions", "bound"):
                nonempty(row[field], f"{key}.{field}")
        checks = row["checks"]
        if set(checks) != {"pr", "release"}:
            raise ValueError(f"{key}: expected PR and release check lists")
        cheap = strings(checks["pr"], f"{key}.checks.pr")
        expensive = strings(checks["release"], f"{key}.checks.release")
        if not (cheap or expensive) or cheap & expensive:
            raise ValueError(f"{key}: missing or duplicated checks")
        if not cheap:
            nonempty(row.get("cost_reason"), f"{key}.cost_reason")
        if cheap - pr_required:
            raise ValueError(f"{key}: missing mandatory PR checks {sorted(cheap - pr_required)}")
        if (cheap | expensive) - release_required:
            raise ValueError(f"{key}: missing mandatory release checks {sorted((cheap | expensive) - release_required)}")
    return len(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inventory", type=Path)
    parser.add_argument("pr_plan", type=Path)
    parser.add_argument("release_plan", type=Path)
    args = parser.parse_args()
    try:
        count = validate(read(args.inventory), read(args.pr_plan), read(args.release_plan))
    except (OSError, KeyError, TypeError, ValueError, AttributeError) as error:
        print(f"INVALID: {error}", file=sys.stderr)
        return 2
    print(f"DECLARED_COVERAGE_OK: {count} invariants; execution and semantic completeness not checked")
    return 0


if __name__ == "__main__":
    sys.exit(main())
