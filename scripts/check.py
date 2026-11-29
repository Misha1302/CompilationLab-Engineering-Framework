"""Validate the complete registry, references, dependency DAG, profiles and skill fixtures."""
import argparse
from datetime import date
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

from jsonschema import Draft202012Validator, FormatChecker
from library import ROOT, ORIGINS, confined, dependencies, index, read, records
from route import FLAGS
from trace import validate as trace


INLINE_LINK = re.compile(r"\[([^\]\n]*)\]\(([^\s)]+)\)")


def require(ok, message):
    if not ok:
        raise ValueError(message)


# Public v1 compatibility floor. New IDs are allowed; removal needs a major-version decision.
V1_CORE = {
    "methods": {f"M{n:02}" for n in range(1, 19)},
    "profiles": set("prototype standard-product production-critical high-security mission-critical".split()),
    "playbooks": set("new-product business-idea competitors architecture feature spec-change bug unknown-error audit "
                     "test-audit security-audit ux-audit optimize release incident restore modernize".split()),
    "skills": set("engineering-orchestrator research-orchestrator product-orchestrator quality-orchestrator "
                  "security-orchestrator release-orchestrator contract-review interface-review".split()),
}


def check_core(tables):
    for family, keys in V1_CORE.items():
        missing = keys - tables[family].keys()
        require(not missing, f"Missing public {family} IDs: {sorted(missing)}")
    for n in range(1, 43):
        key = f"OWN-{n:03}"
        row = tables["requirements"].get(key)
        require(row and row["section"] == n and row["origin"] == "OWNER_REQUIREMENT",
                f"Missing or reassigned owner requirement {key}")


def markdown_prose(text):
    """Extract lines outside top-level Markdown code fences used in the manuals."""
    fence = ""
    lines = []
    for line in text.splitlines():
        match = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
        if match:
            marker, rest = match.groups()
            if not fence and (marker[0] == "~" or "`" not in rest):
                fence = marker
                continue
            if fence and marker.startswith(fence) and not rest.strip():
                fence = ""
                continue
        if not fence:
            lines.append(line)
    return "\n".join(lines)


def heading_anchors(prose):
    """GitHub section IDs for the repository's plain-text ATX headings."""
    anchors = set()
    for line in prose.splitlines():
        heading = re.match(r"^ {0,3}#{1,6}[ \t]+(.*)$", line)
        if not heading:
            continue
        title = re.sub(r"[ \t]+#+[ \t]*$", "", heading[1]).strip()
        base = re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-")
        anchor = base
        number = 0
        while anchor in anchors:
            number += 1
            anchor = f"{base}-{number}"
        anchors.add(anchor)
    return anchors


def check_skill_links(name, path, body, required, method_paths):
    destinations = set()
    for label, dest in INLINE_LINK.findall(markdown_prose(body)):
        url = urlsplit(dest)
        target = None
        if url.path and not (url.scheme or url.netloc):
            target = (path.parent / unquote(url.path)).resolve()
            destinations.add(target)
        if label in method_paths:
            require(target == method_paths[label], f"{name}: {label} links to wrong method: {dest}")
    for method in required:
        require(method_paths[method] in destinations, f"{name}: missing link to {method}")


def check(root=ROOT, today=None):
    today = today or date.today()
    tables = {}
    for name in ["methods", "sources", "skills", "profiles", "playbooks", "requirements"]:
        rows = records(root, name + ("-*.json" if name in ("methods", "sources") else ".json"))
        schema = read(root / "schemas" / (name+".schema.json"))
        Draft202012Validator.check_schema(schema)
        Draft202012Validator(schema, format_checker=FormatChecker()).validate(rows)
        tables[name] = index(rows)
    methods, sources, skills = (tables[n] for n in ["methods", "sources", "skills"])
    check_core(tables)
    dependencies(methods, methods)
    def refs(used, available, owner):
        require(set(used) <= set(available), f"Unknown references in {owner}: {set(used)-set(available)}")
    method_paths = {m: confined(root, row["path"]) for m, row in methods.items()}
    for m, row in methods.items():
        require(method_paths[m].is_file(), m+" missing document")
        refs(row["related_skills"], skills, m)
        refs(row["sources"], sources, m)
        require(row["origin"] in ORIGINS, m+" origin")
    for s, row in sources.items():
        age = (today-date.fromisoformat(row["accessed"])).days
        require(age >= -1, s+" future source")
        if age > 365:
            print("REVIEW_DUE", s)
    for k, row in skills.items():
        path = confined(root, row["path"])
        body = path.read_text()
        head = re.match(r"^---\nname: ([a-z0-9-]+)\ndescription: (.+)\n---\n", body)
        require(head and head[1] == k == path.parent.name and len(k) < 64 and path.name=="SKILL.md", k+" frontmatter")
        refs(row["methods"], methods, k)
        check_skill_links(k, path, body, row["methods"], method_paths)
        refs([row["near_neighbor"]], skills, k)
    for k, row in tables["profiles"].items():
        parts = [set(row[s]) for s in ("must","should","optional","conditional")]
        require(set.union(*parts) == set(methods) and sum(map(len, parts)) == len(methods), k+" profile partition")
        refs(row["conditional"].values(), FLAGS, k)
    for k, row in tables["playbooks"].items():
        refs(row["methods"], methods, k)
        refs([row["skill"]], skills, k)
    reqs = tables["requirements"]
    require({r["section"] for r in reqs.values()} == set(range(1,43)), "Unmapped owner section")
    for k, row in reqs.items():
        require(row["origin"] in ORIGINS, k+" origin")
        for target in row["targets"]:
            require(confined(root, target).exists(), f"{k} missing {target}")
    cases = read(root/"tests/skill-scenarios.json")
    categories = set("normal incomplete ambiguous missing-tool unavailable-source contradiction premature false-positive unverified".split())
    require({(c["skill"],c["case"]) for c in cases} == {(s,k) for s in skills for k in categories}
            and len(cases) == len(skills)*len(categories), "Missing or duplicated skill case")
    controls = read(root/"tests/positive-controls.json")
    require(set(controls) == set(skills) and all(isinstance(v, str) and v.strip() for v in controls.values()),
            "Missing positive skill control")
    for c in cases:
        require(all(c.get(k) for k in ("prompt","oracle","disqualifier")), "Missing behavioral oracle")
    anchors = {}
    for md in root.rglob("*.md"):
        if any(part.startswith(".") for part in md.relative_to(root).parts):
            continue
        for _, dest in INLINE_LINK.findall(markdown_prose(md.read_text())):
            url = urlsplit(dest)
            if url.scheme or url.netloc:
                continue
            path = (md.parent / unquote(url.path)).resolve() if url.path else md.resolve()
            require(path.is_relative_to(root.resolve()) and path.exists(), f"{md.name}: broken link {dest}")
            if url.fragment and path.suffix.lower() == ".md" and path.is_file():
                if path not in anchors:
                    anchors[path] = heading_anchors(markdown_prose(path.read_text()))
                require(unquote(url.fragment) in anchors[path], f"{md.name}: missing section {dest}")
    trace(root/"examples/order",root/"examples/order/trace.json")
    return {k:len(v) for k,v in tables.items()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    print(check(args.root.resolve()))
