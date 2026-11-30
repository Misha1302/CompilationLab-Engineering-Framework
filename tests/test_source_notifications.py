from datetime import date
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from source_notifications import compare


class SourceNotificationsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = "https://github.com/ossf/scorecard"
        self.pin = dict(id="B36", source_url=self.source, tag="v1", pinned_on="2026-01-01")
        self.registry = {"B36": dict(url=self.source)}
        self.item = dict(id="B36", url="https://api.github.com/repos/ossf/scorecard/releases/latest",
                         observed_on="2026-01-08", http_status=200, body="release.json")

    def capture(self, tag, **extra):
        payload = dict(tag_name=tag, draft=False, prerelease=False, html_url=self.source + "/releases/tag/" + tag)
        content = json.dumps({**payload, **extra}).encode()
        (self.root / self.item["body"]).write_bytes(content)
        self.item["sha256"] = hashlib.sha256(content).hexdigest()

    def compare(self, *, pins=None, snapshot=None):
        return compare([self.pin] if pins is None else pins, [self.item] if snapshot is None else snapshot,
                       self.root, self.registry, as_of=date(2026, 1, 10), max_age_days=2)

    def test_labelled_pairs_and_metadata_churn(self):
        alerts = []
        for tag, metadata in (("v1", {}), ("v1", {"body": "rewritten notes"}),
                              ("v1", {"download_count": 123}), ("v2", {}), ("v0", {})):
            self.capture(tag, **metadata)
            alerts.append(self.compare()[0]["status"])
        self.assertEqual(0, alerts[:3].count("VERSION_CHANGED"))
        self.assertEqual(["UNCHANGED"] * 3, alerts[:3])
        self.assertEqual(["VERSION_CHANGED"] * 2, alerts[3:])

    def test_same_change_same_notification(self):
        self.capture("v2")
        first = self.compare()
        self.capture("v2", body="more metadata")
        self.item["observed_on"] = "2026-01-10"
        self.assertEqual(first, self.compare())
        self.capture("v3")
        self.assertNotEqual(first[0]["notification_id"], self.compare()[0]["notification_id"])

    def test_incomplete_observations(self):
        self.capture("v2")
        for change in (dict(observed_on="2026-01-07"), dict(observed_on="2026-01-11"),
                       dict(observed_on="2025-12-31"), dict(url="https://example.org"),
                       dict(http_status=404), dict(body="../secret"), dict(sha256="0" * 64)):
            with self.subTest(change=change):
                row, = self.compare(snapshot=[{**self.item, **change}])
                self.assertEqual(row["status"], "INSUFFICIENT_EVIDENCE")
                self.assertNotIn("notification_id", row)
        for change in (dict(draft=True), dict(prerelease=True), dict(html_url=self.source),
                       dict(tag_name="v1\nv2")):
            self.capture("v2", **change)
            self.assertEqual(self.compare()[0]["status"], "INSUFFICIENT_EVIDENCE")
        self.assertEqual(self.compare(snapshot=[])[0]["status"], "INSUFFICIENT_EVIDENCE")

    def test_invalid_or_ambiguous_evidence(self):
        content = b'{"draft":true,"draft":false}'
        (self.root / self.item["body"]).write_bytes(content)
        self.item["sha256"] = hashlib.sha256(content).hexdigest()
        self.assertEqual(self.compare()[0]["reason"], "ambiguous response field")
        for pins, snapshot in (([self.pin, self.pin], []), ([self.pin], [self.item, self.item]),
                               ([{**self.pin, "source_url": "https://github.com/other/fork"}], []), ([], [])):
            with self.subTest(pins=pins), self.assertRaises(ValueError):
                self.compare(pins=pins, snapshot=snapshot)


if __name__ == "__main__":
    unittest.main()
