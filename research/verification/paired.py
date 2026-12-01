"""Audit stored trial outputs and estimate matched differences locally."""
import argparse
from collections import defaultdict
from decimal import Decimal
import json
from math import comb
from pathlib import Path
import runpy
from statistics import median

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ARMS = ("with", "without")
METRICS = ("milliseconds", "charge_micros", "missed_defects", "retries")
INSUFFICIENT = "INSUFFICIENT_EVIDENCE"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def count(value):
    require(type(value) is int and value >= 0, "expected a nonnegative integer")
    return value


def millis(seconds):
    value = Decimal(str(seconds)) * 1000
    require(value.is_finite() and value >= 0 and value == value.to_integral_value(), "invalid duration")
    return int(value)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def estimate(pairs, independent=False):
    """One unit per independent task; unknown measurements are JSON null."""
    require(isinstance(pairs, list) and pairs, "empty matched series")
    units = [row["unit"] for row in pairs]
    require(all(isinstance(u, str) and u for u in units) and len(set(units)) == len(units), "invalid unit IDs")
    require(type(independent) is bool, "independence declaration must be boolean")
    result = {}
    for key in METRICS:
        differences = []
        totals = dict.fromkeys(ARMS, 0)
        for row in pairs:
            a, b = [row[arm][key] for arm in ARMS]
            for value in (a, b):
                if value is not None:
                    count(value)
            if a is None or b is None:
                continue
            differences.append(a - b)
            totals["with"] += a
            totals["without"] += b
        n = len(differences)
        item = {"complete_pairs": n, "missing_pairs": len(units) - n,
                "complete_pair_totals": totals if n else None,
                "median_paired_difference": median(differences) if n else None, "median_ci_95": INSUFFICIENT}
        # Exact two-sided order-statistic interval for the population median of independent differences.
        if independent and n == len(units) and n >= 6:
            ordered = sorted(differences)
            tail = 0
            for index in range(n // 2):
                tail += comb(n, index)
                if 40 * tail > 2**n:
                    break
                item["median_ci_95"] = [ordered[index], ordered[-1 - index]]
        result[key] = item
    return result


def budget(plan):
    """Worst-case reservation, in integer millionths of ONE currency. Makes no calls."""
    units, attempts, cap, remaining = [count(plan[k]) for k in (
        "pairs", "attempts_per_arm", "enforced_max_micros_per_attempt", "remaining_micros")]
    require(units > 0 and attempts > 0 and cap > 0, "positive pair, attempt and enforced price caps required")
    maximum = 2 * units * attempts * cap
    return {"upper_bound_micros": maximum, "remaining_micros": remaining,
            "fits_declared_caps": maximum <= remaining}


def skills():
    runs = read(HERE / "matched-runs.json")
    # Frozen scope of the historical eight-skill trial, not the current catalogue.
    historical = {"engineering-orchestrator", "research-orchestrator", "product-orchestrator", "quality-orchestrator", "security-orchestrator", "release-orchestrator", "contract-review", "interface-review"}
    cases = defaultdict(set)
    for r in read(ROOT / "tests/skill-scenarios.json"):
        if r["skill"] in historical:
            cases[r["skill"]].add(r["case"])
    positive = read(ROOT / "tests/positive-controls.json")
    require(set(positive) >= historical == set(cases) and set(runs) == {"core", "positive"}, "rubric sets differ")
    pairs, sums = {}, {arm: defaultdict(int) for arm in ARMS}
    durations = {arm: [] for arm in ARMS}
    for batch in runs:
        for record in runs[batch]:
            name, arm = record["skill"], record["arm"]
            require(name in cases and arm in ARMS and record["exit_code"] == 0 and record["tool_calls"] == 0,
                    "invalid completed skill run")
            key = (batch, name)
            pair = pairs.setdefault(key, {"unit": "/".join(key)})
            require(arm not in pair, "duplicate arm")
            expected = cases[name] if batch == "core" else {"confirmed"}
            answers = record["answers"]
            require(len(answers) == len(expected) and {a["case"] for a in answers} == expected,
                    "missing or repeated scored answer")
            valid = {"PASS", "FAIL", "NOT_RUN", "BLOCKED", "FLAKY", "NOT_APPLICABLE", INSUFFICIENT}
            require(all(a["status"] in valid for a in answers), "unknown rating")
            totals = sums[arm]
            totals[batch + "_correct"] += sum((a["status"] == "PASS") == (batch == "positive") for a in answers)
            totals[batch + "_rated"] += len(answers)
            require(len(record["usage"]) == 1, "expected one measured CLI completion")
            usage = record["usage"][0]
            for field in ("input_tokens", "cached_input_tokens", "output_tokens"):
                totals[field] += count(usage[field])
            require(usage["cached_input_tokens"] <= usage["input_tokens"], "cache exceeds total input")
            duration = millis(record["seconds"])
            durations[arm].append(duration)
            pair[arm] = {"milliseconds": duration, "charge_micros": None, "retries": None, "missed_defects": None}
            model = record["model"]
            require(model and pair.setdefault("model", model) == model, "different models within a pair")
    require(len(pairs) == 2 * len(cases) and all(arm in p for p in pairs.values() for arm in ARMS),
            "missing matched batch")
    for arm in ARMS:
        sums[arm]["median_request_ms"] = median(durations[arm])
    return {"observed": sums, "paired": estimate(list(pairs.values()))}


def sql():
    oracle = runpy.run_path(str(HERE / "blind-case.py"))
    original = (HERE / "blind-case.py").read_text().split("def arm(")[0]
    elapsed = dict.fromkeys(ARMS, 0)
    scores, attempts = {}, []
    for name in ("blind-unsupported-model.json", "blind-case.json"):
        trial = read(HERE / name)
        require(trial["frozen_oracle_sha256"] == oracle["digest"](original)
                and trial["task_sha256"] == oracle["digest"](oracle["TASK"]), "SQL oracle or task drift")
        mapping = trial["reveal"]
        require(set(mapping) == set(trial["arms"]) and sorted(mapping.values()) == ["control", "with_skill"],
                "invalid anonymous pair")
        status = {}
        for label, record in trial["arms"].items():
            arm = "with" if mapping[label] == "with_skill" else "without"
            elapsed[arm] += millis(record["seconds"])
            status[arm] = record["status"]
            if record["status"] == "OUTPUT":
                require(record["exit_code"] == 0 and record["tool_calls"] == 0, "unexpected SQL trial execution")
                replay = oracle["evaluate"](record["answer"])
                require(replay == record["scorecard"], "SQLite replay disagrees with saved scorecard")
                scores[arm] = {"passed": sum(replay.values()), "checks": len(replay)}
            else:
                require(record["status"] == "BLOCKED" and record["exit_code"] != 0, "unknown SQL outcome")
        attempts.append({"model": trial["model"], "outcomes": status})
    require(all(s == "BLOCKED" for s in attempts[0]["outcomes"].values())
            and all(s == "OUTPUT" for s in attempts[1]["outcomes"].values()), "unexpected archived attempt order")
    pair = {"unit": "invoice-update"}
    for arm in ARMS:
        pair[arm] = {"milliseconds": elapsed[arm], "charge_micros": None, "missed_defects": None, "retries": 1}
    return {"attempts": attempts, "replayed_checks": scores, "paired_including_blocked_attempt": estimate([pair])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--ledger", type=Path, help="prospective completed pairs, see paired.md")
    source.add_argument("--budget", type=Path, help="offline preflight, exits 1 if declared budget exceeded")
    args = parser.parse_args()
    try:
        if args.budget:
            result = budget(read(args.budget))
        elif args.ledger:
            data = read(args.ledger)
            result = estimate(data["pairs"], data.get("independent_units", False))
        else:
            result = {"skills": skills(), "sql": sql()}
        print(json.dumps(result, indent=2, allow_nan=False))
        return 0 if result.get("fits_declared_caps", True) else 1
    except (ValueError, KeyError, TypeError, OSError, ArithmeticError) as error:
        parser.exit(2, f"Insufficient or invalid input: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
