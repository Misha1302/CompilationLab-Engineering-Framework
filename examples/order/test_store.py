import concurrent.futures
import sqlite3
import tempfile
import unittest
from pathlib import Path
from store import Conflict, confirm, initialize


class Confirmation(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / "orders.db"
        self.conn = sqlite3.connect(self.db)
        self.addCleanup(self.conn.close)
        initialize(self.conn)

    def test_required_effect(self):
        self.conn.execute("CREATE TRIGGER unavailable BEFORE INSERT ON notifications BEGIN SELECT RAISE(ABORT,'unavailable'); END")
        with self.assertRaises(sqlite3.DatabaseError):
            confirm(self.conn, "one", "op", 100)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM orders").fetchone()[0], 0)

    def test_lost_ack_and_concurrent_clients(self):
        def independent(_):
            conn = sqlite3.connect(self.db)
            try:
                return confirm(conn, "one", "op", 100)
            finally:
                conn.close()
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            ids = list(pool.map(independent, range(12)))
        self.assertEqual(len(set(ids)), 1)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM notifications").fetchone()[0], 1)
        with self.assertRaises(Conflict):
            confirm(self.conn, "one", "op", 101)
        self.assertNotEqual(confirm(self.conn, "two", "op", 101), ids[0])

    def test_bounds(self):
        for bad in [None, "", 0, -1, True, 1.5, 1_000_001]:
            with self.assertRaises(ValueError):
                confirm(self.conn, "one", "op", bad)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM orders").fetchone()[0], 0)
        for val in [1, 1_000_000]:
            self.assertGreater(confirm(self.conn, "one", str(val), val), 0)
