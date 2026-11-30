"""Lint a waiver record, or verify its signed approval and candidate build provenance."""
import argparse
import base64
import hashlib
from datetime import date, datetime, timezone
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from library import read


def evaluate(row, on):
    for key in ("rule", "scope", "risk", "compensation", "owner_role", "approver_role", "review_signal"):
        if not isinstance(row.get(key), str) or not row[key].strip():
            raise ValueError("Missing " + key)
    start, end = (date.fromisoformat(row[k]) for k in ("effective", "expires"))
    if end <= start or not start <= on < end:
        raise ValueError("Exception outside approval window")
    if row.get("status") != "approved":
        raise ValueError("Approval absent")
    return "VALID_RECORD"


def verify_document(path, signature, key, namespace):
    # Parse and verify one snapshot. The signer ID is fixed here; the protected
    # consumer policy binds this key to the named actor and the eligible scope.
    if not isinstance(key, str) or not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/]+={0,2}", key):
        raise ValueError("Invalid trusted Ed25519 public key")
    encoded = key.split()[1]
    if base64.b64encode(base64.b64decode(encoded, validate=True)).decode() != encoded:
        raise ValueError("Noncanonical trusted public key")
    content = path.read_bytes()
    with tempfile.TemporaryDirectory() as tmp:
        snapshot = Path(tmp) / "document.json"
        snapshot.write_bytes(content)
        signers = Path(tmp) / "signers"
        signers.write_text("signer " + key + "\n")
        result = subprocess.run(
            ["ssh-keygen", "-Y", "verify", "-I", "signer", "-f", str(signers),
             "-n", namespace, "-s", str(signature.resolve())],
            input=content, capture_output=True, timeout=10,
        )
        if result.returncode:
            raise ValueError("Invalid signature for " + namespace)
        return read(snapshot)


def verify(approval, provenance, artifact, policy, revision, rule, scope, today):
    if not isinstance(revision, str) or not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", revision):
        raise ValueError("Expected full consumer source commit")
    if not isinstance(policy["repository"], str) or not policy["repository"].strip():
        raise ValueError("Missing trusted repository")
    if not today < date.fromisoformat(policy["expires"]):
        raise ValueError("Trust policy expired")
    revoked = policy["revoked_waivers"]
    if not isinstance(revoked, list) or not all(isinstance(item, str) and item for item in revoked):
        raise ValueError("Invalid revocation list")
    grants = [g for g in policy["grants"] if g["rule"] == rule and g["scope"] == scope]
    if len(grants) != 1:
        raise ValueError("Expected exactly one authority for requested rule and scope")
    grant = grants[0]
    builder = policy["builder"]
    if not all(isinstance(s, str) and s.strip() for s in (builder["id"], builder["recipe"], grant["approver"], grant["role"])):
        raise ValueError("Missing trusted identity or role")
    if builder["key"] == grant["key"] or builder["id"] == grant["approver"]:
        raise ValueError("Build and risk approval require independent signers")
    build = verify_document(provenance, Path(str(provenance) + ".sig"), builder["key"],
                            "compilationlab-build-v1")
    row = verify_document(approval, Path(str(approval) + ".sig"), grant["key"],
                          "compilationlab-waiver-v1")
    evaluate(row, today)
    identifier = row["id"]
    if not isinstance(identifier, str) or not identifier.strip() or identifier in revoked:
        raise ValueError("Invalid or revoked waiver ID")
    if (row["rule"], row["scope"], row["approver"], row["approver_role"]) != (
            rule, scope, grant["approver"], grant["role"]):
        raise ValueError("Approval does not match consumer authority")
    if (build["builder"], build["recipe"]) != (builder["id"], builder["recipe"]):
        raise ValueError("Unexpected build producer or recipe")
    digest = hashlib.sha256()
    with artifact.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    for record in (row, build):
        if (record["repository"], record["revision"], record["artifact_sha256"]) != (
                policy["repository"], revision, digest.hexdigest()):
            raise ValueError("Unexpected repository, revision or candidate bytes")
    return "VERIFIED_EXCEPTION"


def main(args):
    if args[:1] == ["verify"]:
        p = argparse.ArgumentParser(description="Verify an exception using current protected consumer policy.")
        p.add_argument("approval", type=Path)
        for option in ("provenance", "artifact", "policy"):
            p.add_argument("--" + option, type=Path, required=True)
        for option in ("revision", "rule", "scope"):
            p.add_argument("--" + option, required=True)
        a = p.parse_args(args[1:])
        print(verify(a.approval, a.provenance, a.artifact, read(a.policy), a.revision,
                     a.rule, a.scope, datetime.now(timezone.utc).date()))
    else:
        p = argparse.ArgumentParser(description="Lint the record structure and dates; outputs VALID_RECORD.")
        p.add_argument("record", type=Path)
        p.add_argument("--on", type=date.fromisoformat, default=date.today())
        a = p.parse_args(args)
        print(evaluate(read(a.record), a.on))


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as error:
        print("HOLD:", error, file=sys.stderr)
        sys.exit(1)
