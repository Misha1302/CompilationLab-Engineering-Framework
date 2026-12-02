"""Synthetic architecture pilot. No production data, real Judge or service changes."""
import argparse
from collections import deque
from contextlib import closing
from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
import sqlite3
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from architecture import audit, html_report


def trigger_trial(polling):
    schedule = {13, 17, 41}
    calls = []
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE jobs (id INTEGER PRIMARY KEY, done INTEGER NOT NULL)")
        tick = 0

        def trace(sql):
            if sql.startswith("SELECT id FROM jobs"):
                calls.append(tick)

        db.set_trace_callback(trace)
        completed = []
        for tick in range(60):
            if tick in schedule:
                db.execute("INSERT INTO jobs VALUES (?, 0)", (tick,))
            if polling or tick in schedule:
                for (ident,) in db.execute("SELECT id FROM jobs WHERE done=0").fetchall():
                    db.execute("UPDATE jobs SET done=1 WHERE id=?", (ident,))
                    completed.append(ident)
        return dict(completed=completed, queries=len(calls),
                    idle_queries=sum(t not in schedule for t in calls), ticks=60)


def pool_trial(catalog_size, shared):
    # Deterministic scheduling model; never executes programs or spawns workers.
    slots = 4 if shared else catalog_size
    jobs = deque([(0, True), (1, False), (2, False), (3, False), (4, False)])
    completed, blocked = [], []
    ticks = 0
    while jobs:
        ticks += 1
        for _ in range(min(slots, len(jobs))):
            ident, bad = jobs.popleft()
            (blocked if bad else completed).append(ident)
    return dict(catalog=catalog_size, modeled_slots=slots, completed=completed,
                blocked=blocked, ticks=ticks)


def storage_trial(cleanup):
    # Actual SQLite files, scoped to a disposable directory owned by this trial.
    with tempfile.TemporaryDirectory(prefix="architecture-pilot-") as root:
        path = Path(root)
        main = path / "main.db"
        with closing(sqlite3.connect(main)) as db:
            db.execute("CREATE TABLE durable (value TEXT)")
            db.execute("INSERT INTO durable VALUES ('preserve')")
            db.commit()
        for i in range(30):
            test = path / ("test-%d.db" % i)
            with closing(sqlite3.connect(test)) as db:
                db.execute("CREATE TABLE synthetic (value INTEGER)")
                db.execute("INSERT INTO synthetic VALUES (?)", (i,))
                db.commit()
            if cleanup:
                test.unlink()
        with closing(sqlite3.connect(main)) as db:
            retained = db.execute("SELECT value FROM durable").fetchone()[0]
        return dict(temporary_files=len(list(path.glob("test-*.db"))),
                    permanent_files=int(main.is_file()), retained=retained, cycles=30)


def authority_trial(single):
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE authority (allowed INTEGER)")
        db.execute("INSERT INTO authority VALUES (0)")
        if not single:
            db.execute("CREATE TABLE copied (allowed INTEGER)")
            db.execute("INSERT INTO copied VALUES (0)")
        db.execute("UPDATE authority SET allowed=1")
        primary = db.execute("SELECT allowed FROM authority").fetchone()[0]
        secondary = db.execute("SELECT allowed FROM " + ("authority" if single else "copied")).fetchone()[0]
        return dict(reads=[primary, secondary], divergent=int(primary != secondary))


def durable_trial():
    with tempfile.TemporaryDirectory(prefix="architecture-outbox-") as root:
        path = Path(root) / "jobs.db"
        with closing(sqlite3.connect(path)) as db:
            db.executescript("CREATE TABLE jobs (id INTEGER PRIMARY KEY, done INTEGER NOT NULL);"
                             "CREATE TABLE effects (id INTEGER PRIMARY KEY);")
            db.execute("INSERT INTO jobs VALUES (1,0)")
            db.commit()  # Signal is lost; process/connection closes.
        with closing(sqlite3.connect(path)) as db:
            recovered = [r[0] for r in db.execute("SELECT id FROM jobs WHERE done=0")]
            for ident in recovered:
                db.execute("INSERT INTO effects VALUES (?)", (ident,))
                db.rollback()  # Failure between effect and durable completion.
            after_rollback = db.execute("SELECT count(*) FROM effects").fetchone()[0]
            for ident in recovered + recovered:  # Retry, including duplicate delivery.
                with db:
                    db.execute("INSERT OR IGNORE INTO effects VALUES (?)", (ident,))
                    db.execute("UPDATE jobs SET done=1 WHERE id=?", (ident,))
        with closing(sqlite3.connect(path)) as db:
            done = db.execute("SELECT count(*) FROM jobs WHERE done=1").fetchone()[0]
            effects = db.execute("SELECT count(*) FROM effects").fetchone()[0]
            return dict(recovered=recovered, after_rollback=after_rollback, done=done,
                        effects=effects)


def run():
    return dict(
        scope="SYNTHETIC_ONLY",
        triggers={"polling": trigger_trial(True), "events": trigger_trial(False)},
        pool={"dedicated": [pool_trial(n, False) for n in (10, 100, 1000)],
              "shared": [pool_trial(n, True) for n in (10, 100, 1000)]},
        storage={"retained": storage_trial(False), "cleanup": storage_trial(True)},
        authority={"duplicated": authority_trial(False), "single": authority_trial(True)},
        durable=durable_trial())


def inputs(evidence, now):
    common = dict(schema=1, environment="synthetic", scope="architecture-pilot", basis="synthetic")
    source = "pilot-results.json"

    def resource(ident, kind, count, allocation="shared", life="permanent"):
        return dict(id=ident, kind=kind, lifetime=life, count=count,
                    allocation=allocation, owner="synthetic-pilot",
                    purpose="Illustrative model", source=source)

    def state(revision, good, timestamp):
        storage = evidence["storage"]["cleanup" if good else "retained"]
        trigger = evidence["triggers"]["events" if good else "polling"]
        pool = evidence["pool"]["shared" if good else "dedicated"][-1]
        authority = evidence["authority"]["single" if good else "duplicated"]
        resources = [resource("core-db", "database", storage["permanent_files"]),
                     resource("judge-slots", "worker", pool["modeled_slots"],
                              "shared" if good else "per_entity"),
                     resource("durable-queue", "queue", 1)]
        if storage["temporary_files"]:
            resources.append(resource("retained-test-dbs", "database",
                                      storage["temporary_files"], "per_job", "temporary"))
        if not good:
            resources.append(resource("clocker", "poller", 1, "dedicated"))
        metrics = [dict(id="idle-queries", value=trigger["idle_queries"], unit="count/60-ticks", source=source),
                   dict(id="authority-divergence", value=authority["divergent"], unit="count", source=source)]
        return common | dict(revision=revision, observed_at=timestamp.isoformat(),
                             coverage={k: "COMPLETE" for k in ("database", "worker", "queue", "poller")},
                             resources=resources, metrics=metrics)

    def rule(ident, typ, **details):
        return dict(id=ident, type=typ, required=True, owner="synthetic-pilot",
                    reason="Frozen pilot predicate; not a universal product threshold", **details)

    policy = common | dict(max_age_hours=24, rules=[
        rule("F01-idle", "metric", metric="idle-queries", unit="count/60-ticks", max=0),
        rule("F02-growth", "growth", kind="worker", lifetime="permanent", max_delta=0),
        rule("F03-capacity", "count", kind="worker", lifetime="permanent", max=4),
        rule("F04-main", "count", kind="database", lifetime="permanent", max=1),
        rule("F04-temp", "count", kind="database", lifetime="temporary", max=0),
        rule("F04-lifecycle", "lifecycle", kind="database"),
        rule("F07-authority", "metric", metric="authority-divergence", unit="count", max=0)])
    return policy, state("synthetic-baseline", True, now - timedelta(minutes=1)), \
        state("synthetic-candidate", True, now), state("synthetic-counterexample", False, now)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()
    evidence = run()
    now = datetime.now(timezone.utc)
    policy, baseline, good, bad = inputs(evidence, now)
    passed = audit(policy, baseline, good, now=now)
    failed = audit(policy, baseline, bad, now=now)
    if args.output_dir:
        args.output_dir.mkdir(parents=True, exist_ok=False)
        for file, value in (("pilot-results.json", evidence), ("policy.json", policy),
                            ("baseline.json", baseline), ("current.json", good), ("counterexample.json", bad),
                            ("candidate-report.json", passed), ("counterexample-report.json", failed)):
            (args.output_dir / file).write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
        (args.output_dir / "candidate.html").write_text(html_report(passed), encoding="utf-8")
        (args.output_dir / "counterexample.html").write_text(html_report(failed), encoding="utf-8")
    print(json.dumps({"measurements": evidence, "candidate": passed["result"],
                      "counterexample": failed["result"]}, sort_keys=True))
    return int(passed["result"] != "PREDICATES_PASS" or failed["result"] != "HOLD")


if __name__ == "__main__":
    raise SystemExit(main())
