from datetime import date
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from waiver import verify


class ApprovalProvenanceTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.revision = "ab" * 20
        self.today = date(2026, 11, 30)
        self.artifact = self.root / "candidate"
        self.artifact.write_bytes(b"synthetic release")
        self.builder_key = self.key("build")
        self.owner_key = self.key("risk")
        self.build = dict(repository="test/consumer", revision=self.revision,
                          artifact_sha256=hashlib.sha256(self.artifact.read_bytes()).hexdigest(),
                          builder="packager", recipe="locked-build-v1")
        self.row = dict(self.build, id="qualified-offline-lab", status="approved",
                        approver="reviewer", rule="hardware", scope="lab", risk="missing device",
                        compensation="withhold public release", owner_role="lab lead",
                        approver_role="lab reviewer", review_signal="device arrives",
                        effective="2026-11-29", expires="2026-12-01")
        del self.row["builder"], self.row["recipe"]
        self.policy = dict(repository=self.build["repository"], expires="2026-12-05", revoked_waivers=[],
                           builder=dict(id="packager", recipe="locked-build-v1", key=self.public_key(self.builder_key)),
                           grants=[dict(rule="hardware", scope="lab", approver="reviewer", role="lab reviewer",
                                        key=self.public_key(self.owner_key))])
        self.approval = self.root / "approval.json"
        self.provenance = self.root / "provenance.json"
        self.sign(self.row, self.approval, self.owner_key, "compilationlab-waiver-v1")
        self.sign(self.build, self.provenance, self.builder_key, "compilationlab-build-v1")

    def key(self, name):
        key = self.root / name
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
        return key

    def public_key(self, key):
        return " ".join(Path(str(key) + ".pub").read_text().split()[:2])

    def sign(self, document, path, key, namespace):
        path.write_text(json.dumps(document))
        Path(str(path) + ".sig").unlink(missing_ok=True)
        subprocess.run(["ssh-keygen", "-Y", "sign", "-q", "-f", str(key), "-n", namespace, str(path)], check=True)

    def verify(self, **kw):
        args = dict(approval=self.approval, provenance=self.provenance, artifact=self.artifact,
                    policy=self.policy, revision=self.revision, rule="hardware", scope="lab", today=self.today)
        return verify(**{**args, **kw})

    def test_scope_revocation_key_rotation_and_expiry(self):
        self.assertEqual(self.verify(), "VERIFIED_EXCEPTION")
        policies = [
            dict(revoked_waivers=[self.row["id"]]), dict(expires=self.today.isoformat()),
            dict(grants=[]), dict(builder=dict(id="packager", recipe="locked-build-v1", key=self.public_key(self.key("new")))),
            dict(builder=dict(id="packager", recipe="locked-build-v1", key=self.public_key(self.owner_key))),
            dict(builder=dict(id="wrong-builder", recipe="locked-build-v1", key=self.public_key(self.builder_key))),
            dict(builder={**self.policy["builder"], "recipe": "other"}), dict(repository="different/repo"), dict(grants=self.policy["grants"] * 2),
        ]
        for change in policies:
            with self.subTest(change=list(change)), self.assertRaises(ValueError):
                self.verify(policy={**self.policy, **change})
        for change in [dict(scope="public"), dict(rule="unrelated"), dict(revision="dc" * 20),
                       dict(today=date(2026, 12, 1)), dict(today=date(2026, 11, 28))]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.verify(**change)

    def test_tampering_and_signed_but_unauthorized_claims(self):
        self.artifact.write_bytes(b"other bytes")
        with self.assertRaises(ValueError):
            self.verify()
        self.artifact.write_bytes(b"synthetic release")
        for field in ("scope", "approver_role", "approver", "artifact_sha256", "status"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.sign({**self.row, field: "other"}, self.approval, self.owner_key, "compilationlab-waiver-v1")
                self.verify()
        self.sign(self.row, self.approval, self.owner_key, "compilationlab-build-v1")
        with self.assertRaises(ValueError):
            self.verify()
        self.sign(self.row, self.approval, self.owner_key, "compilationlab-waiver-v1")
        self.provenance.write_text(self.provenance.read_text() + "\n")
        with self.assertRaises(ValueError):
            self.verify()

    def test_reject_signed_ambiguous_document(self):
        # A signature over duplicate JSON keys still leaves consumers free to
        # interpret those keys differently. The shared JSON loader rejects it.
        self.approval.write_text('{"scope":"public",' + json.dumps(self.row)[1:])
        signature = Path(str(self.approval) + ".sig")
        signature.unlink()
        subprocess.run(["ssh-keygen", "-Y", "sign", "-q", "-f", str(self.owner_key),
                        "-n", "compilationlab-waiver-v1", str(self.approval)], check=True)
        with self.assertRaisesRegex(ValueError, "Repeated JSON key"):
            self.verify()

    def test_both_signed_documents_required(self):
        wrong = self.key("unknown")
        self.sign(self.row, self.approval, wrong, "compilationlab-waiver-v1")
        with self.assertRaises(ValueError):
            self.verify()
        self.sign(self.row, self.approval, self.owner_key, "compilationlab-waiver-v1")
        Path(str(self.provenance) + ".sig").unlink()
        with self.assertRaises((ValueError, OSError)):
            self.verify()


if __name__ == "__main__":
    unittest.main()
