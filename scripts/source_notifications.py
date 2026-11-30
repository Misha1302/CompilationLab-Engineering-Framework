"""Compare reviewed source pins with separate offline captures of GitHub stable releases."""
import argparse
from datetime import date
import hashlib
import json
from pathlib import Path
import re
import sys
from urllib.parse import quote

from library import ROOT, confined, index, read, records


def compare(pins, snapshot, directory, registry, *, as_of, max_age_days):
    if max_age_days < 0:
        raise ValueError("max_age_days must be nonnegative")
    if not isinstance(pins, list) or not isinstance(snapshot, list):
        raise ValueError("pins and observations must be arrays")
    if not pins:
        raise ValueError("no tracked sources")
    observed = index(snapshot)
    results = []
    for source_id, pin in sorted(index(pins).items()):
        # Derive the feed from the exact reviewed registry locator. A capture
        # of a fork, unrelated repository or prerelease is not interchangeable.
        source = registry[source_id]["url"]
        if source != pin["source_url"]:
            raise ValueError(f"{source_id}: registry locator differs from reviewed pin")
        match = re.fullmatch(r"https://github\.com/([A-Za-z0-9._-]+/[A-Za-z0-9._-]+)/?", source)
        if not match:
            raise ValueError(f"{source_id}: unsupported source; expected a GitHub repository")
        repo = match.group(1)
        pinned = pin["tag"]
        if not valid_tag(pinned):
            raise ValueError(f"{source_id}: invalid pinned tag")
        pinned_on = date.fromisoformat(pin["pinned_on"])
        if pinned_on > as_of:
            raise ValueError(f"{source_id}: pin is dated after evaluation")
        row = dict(id=source_id, pinned=pinned)
        results.append(row)
        try:
            if source_id not in observed:
                raise ValueError("missing observation")
            item = observed[source_id]
            if item["url"] != f"https://api.github.com/repos/{repo}/releases/latest":
                raise ValueError("wrong observation endpoint")
            day = date.fromisoformat(item["observed_on"])
            age = (as_of - day).days
            if age < 0 or day < pinned_on or age > max_age_days:
                raise ValueError("observation outside comparison window")
            if item["http_status"] != 200:
                raise ValueError("release feed unavailable")
            path = confined(directory, item["body"])
            if not path.is_file():
                raise ValueError("missing capture file")
            with path.open("rb") as stream:
                body = stream.read(16 * 1024 * 1024 + 1)
            if len(body) > 16 * 1024 * 1024:
                raise ValueError("capture exceeds 16 MiB")
            if hashlib.sha256(body).hexdigest() != item["sha256"]:
                raise ValueError("capture digest mismatch")
            # Parse the same bytes whose digest was verified.
            payload = json.loads(body, object_pairs_hook=unique_fields)
            if (not isinstance(payload, dict) or payload.get("draft") is not False
                    or payload.get("prerelease") is not False):
                raise ValueError("response is not a published stable release")
            tag = payload["tag_name"]
            if not valid_tag(tag):
                raise ValueError("invalid observed tag")
            tag_url = f"https://github.com/{repo}/releases/tag/{quote(tag, safe='/')}"
            if payload.get("html_url") != tag_url:
                raise ValueError("release identity mismatch")
        except (OSError, KeyError, TypeError, ValueError) as error:
            row.update(status="INSUFFICIENT_EVIDENCE", reason=str(error))
            continue
        row.update(observed=tag, status="UNCHANGED" if tag == pinned else "VERSION_CHANGED")
        if tag != pinned:
            # The same review item keeps its ID across polls. Neither source
            # metadata nor the capture time changes the reviewed version pair.
            key = json.dumps([source_id, source, pinned, tag], separators=(",", ":")).encode()
            row["notification_id"] = hashlib.sha256(key).hexdigest()
    return results


def valid_tag(tag):
    return isinstance(tag, str) and 0 < len(tag) <= 255 and not any(
        c.isspace() or ord(c) < 32 or ord(c) == 127 for c in tag
    )


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("ambiguous response field")
        result[key] = value
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pins", type=Path, required=True)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--as-of", type=date.fromisoformat, required=True)
    parser.add_argument("--max-age-days", type=int, required=True)
    args = parser.parse_args()
    try:
        if args.pins.samefile(args.snapshot):
            raise ValueError("pins and observation manifest must be separate files")
        report = compare(read(args.pins), read(args.snapshot), args.snapshot.resolve().parent,
                         index(records(ROOT, "sources-*.json")), as_of=args.as_of,
                         max_age_days=args.max_age_days)
        print(json.dumps(report, indent=2))
    except (OSError, ValueError, TypeError, KeyError) as error:
        print("Invalid comparison:", error, file=sys.stderr)
        return 2
    if any(row["status"] == "INSUFFICIENT_EVIDENCE" for row in report):
        return 2
    return int(any(row["status"] == "VERSION_CHANGED" for row in report))


if __name__ == "__main__":
    sys.exit(main())
