from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from examples.reconfiguration.controller import Controller, Interrupted


class GlobalInvariantTests(unittest.TestCase):
    def make_controller(self, cls=Controller):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        return cls(Path(temp.name)), Path(temp.name)

    def assert_recovered(self, controller):
        # Observe both stores and the public admission decision, not a success return value.
        self.assertEqual(controller.state()[:3], (1, 2, "ready"))
        self.assertEqual(controller.observed(), (1, 2))
        self.assertTrue(controller.admits())

    def test_normal_change(self):
        c, _ = self.make_controller()
        self.assertTrue(c.admits())
        c.begin(2, 10)
        self.assertFalse(c.admits())
        c.reconcile()
        self.assert_recovered(c)

    def test_restart_at_every_durable_boundary(self):
        for point in ("after_begin", "after_apply", "after_verify", "after_finish"):
            with self.subTest(point=point):
                c, directory = self.make_controller()
                c.begin(2, 10)
                self.assertFalse(c.admits())
                if point != "after_begin":
                    with self.assertRaises(Interrupted):
                        c.reconcile(interrupt=point)
                restarted = Controller(directory)
                if point != "after_finish":
                    self.assertFalse(restarted.admits())
                restarted.reconcile()
                restarted.reconcile()
                self.assert_recovered(restarted)

    def test_unavailable_dependency_alerts_without_unsafe_resume(self):
        c, _ = self.make_controller()
        c.begin(2, 10)
        c.reconcile(available=False)
        self.assertFalse(c.admits())
        self.assertFalse(c.alert_due(9))
        self.assertTrue(c.alert_due(10))
        c.reconcile()
        self.assert_recovered(c)
        self.assertFalse(c.alert_due(10))

    def test_explicit_hold_survives_recovery(self):
        c, directory = self.make_controller()
        c.hold(True)
        c.begin(2, 10)
        c = Controller(directory)
        c.reconcile()
        self.assertEqual(c.state()[:3], (1, 2, "ready"))
        self.assertFalse(c.admits())
        c.hold(False)
        self.assert_recovered(c)

    def test_drift_or_overlapping_request_cannot_admit(self):
        c, _ = self.make_controller()
        c.begin(2, 10)
        with self.assertRaises(ValueError):
            c.begin(1, 10)
        c.reconcile()
        c.apply(1, 3)  # Actual configuration drift at the same generation.
        self.assertFalse(c.admits())

    def test_oracle_kills_missing_finish_mutant(self):
        class MissingFinish(Controller):
            def finish(self, generation):
                pass
        c, directory = self.make_controller(MissingFinish)
        c.begin(2, 10)
        c.reconcile()
        restarted = MissingFinish(directory)
        restarted.reconcile()
        self.assertEqual(restarted.observed(), (1, 2))
        with self.assertRaises(AssertionError):
            self.assert_recovered(restarted)
        self.assertTrue(restarted.alert_due(10))


if __name__ == "__main__":
    unittest.main()
