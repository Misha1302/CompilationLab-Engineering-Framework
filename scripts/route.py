"""Show the playbook and selected context for a project. This command has no side effects."""
import argparse
import json
from library import ROOT, dependencies, index, records

FLAGS = {"personal_data", "external_contract", "external_users", "latency_target", "spend_limit"}


def route(root, playbook, profiles, flags):
    books = index(records(root, "playbooks.json"))
    catalog = index(records(root, "methods-*.json"))
    variants = index(records(root, "profiles.json"))
    if set(flags) - FLAGS:
        raise ValueError("Unknown condition")
    if playbook not in books or not profiles or any(p not in variants for p in profiles):
        raise ValueError("Unknown playbook or profile")
    flow = books[playbook]
    required = set()
    for name in profiles:
        p = variants[name]
        required.update(p["must"])
        required.update(k for k, flag in p["conditional"].items() if flag in flags)
    topics = flow["methods"]
    return dict(playbook=playbook, skill=flow["skill"], first_read=catalog[topics[0]]["path"],
                steps=flow["steps"], decision=flow["decision"], output=flow["output"], done=flow["done"],
                task_methods=topics, prerequisite_order=dependencies(catalog, topics),
                project_required=sorted(required), deferred_context=sorted(required-set(topics)))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("playbook")
    p.add_argument("--profile", action="append", required=True)
    p.add_argument("--flag", action="append", choices=sorted(FLAGS), default=[])
    a = p.parse_args()
    try:
        print(json.dumps(route(ROOT, a.playbook, a.profile, a.flag), ensure_ascii=False, indent=2))
    except ValueError as e:
        p.exit(2, str(e)+"\n")
