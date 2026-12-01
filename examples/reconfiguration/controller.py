"""Synthetic single-writer controller; independent durable stores, not a production scheduler."""
from contextlib import closing
import sqlite3


class Interrupted(RuntimeError):
    pass


class Controller:
    def __init__(self, directory):
        self.control = directory / "control.db"
        self.worker = directory / "worker.db"
        with closing(sqlite3.connect(self.control)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS desired (id INTEGER PRIMARY KEY CHECK(id=1), "
                       "generation INTEGER, ram INTEGER, phase TEXT, deadline INTEGER, held INTEGER)")
            db.execute("INSERT OR IGNORE INTO desired VALUES (1, 0, 3, 'ready', 0, 0)")
        with closing(sqlite3.connect(self.worker)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS actual (id INTEGER PRIMARY KEY CHECK(id=1), "
                       "generation INTEGER, ram INTEGER)")
            db.execute("INSERT OR IGNORE INTO actual VALUES (1, 0, 3)")

    def state(self):
        with closing(sqlite3.connect(self.control)) as db:
            return db.execute("SELECT generation, ram, phase, deadline, held FROM desired").fetchone()

    def observed(self):
        with closing(sqlite3.connect(self.worker)) as db:
            return db.execute("SELECT generation, ram FROM actual").fetchone()

    def begin(self, ram, deadline):
        if ram <= 0:
            raise ValueError("positive RAM required")
        with closing(sqlite3.connect(self.control)) as db, db:
            changed = db.execute("UPDATE desired SET generation=generation+1, ram=?, "
                                 "phase='pending', deadline=? WHERE phase='ready'", (ram, deadline))
            if changed.rowcount != 1:
                raise ValueError("another change is pending")

    def hold(self, enabled):
        with closing(sqlite3.connect(self.control)) as db, db:
            db.execute("UPDATE desired SET held=?", (int(enabled),))

    def apply(self, generation, ram):
        with closing(sqlite3.connect(self.worker)) as db, db:
            db.execute("UPDATE actual SET generation=?, ram=? WHERE generation<=?", (generation, ram, generation))

    def finish(self, generation):
        with closing(sqlite3.connect(self.control)) as db, db:
            db.execute("UPDATE desired SET phase='ready' WHERE generation=? AND phase='pending'", (generation,))

    def reconcile(self, interrupt=None, available=True):
        generation, ram, phase, _, _ = self.state()
        if phase != "pending" or not available:
            return
        self.apply(generation, ram)
        if interrupt == "after_apply":
            raise Interrupted(interrupt)
        if self.observed() != (generation, ram):
            return
        if interrupt == "after_verify":
            raise Interrupted(interrupt)
        self.finish(generation)
        if interrupt == "after_finish":
            raise Interrupted(interrupt)

    def admits(self):
        generation, ram, phase, _, held = self.state()
        return phase == "ready" and not held and self.observed() == (generation, ram)

    def alert_due(self, now):
        _, _, phase, deadline, _ = self.state()
        return phase == "pending" and now >= deadline
