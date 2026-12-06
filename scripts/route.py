"""Show the playbook and selected context for a project. This command has no side effects."""
import argparse
import json
from pathlib import Path
import re
from library import ROOT, dependencies, index, read, records

FLAGS = {"personal_data", "external_contract", "external_users", "latency_target", "spend_limit", "experimental_outcome_quality", "experimental_runtime"}
RUNTIME_ROUTES = {"visual-design", "education", "contest-authoring", "decision-review"}
EXPERIMENTAL_ROUTES = {"presentation", "authored-content", "outcome-quality"} | RUNTIME_ROUTES


def string_list(value, field, *, required=False):
    if not isinstance(value, list) or (required and not value):
        raise ValueError(f"{field}: expected {'a nonempty' if required else 'an'} array of names")
    if any(not isinstance(name, str) or not name.strip() for name in value):
        raise ValueError(f"{field}: expected nonempty strings")
    if len(set(value)) != len(value):
        raise ValueError(f"{field}: duplicate name")
    return value


def project_settings(path, version, books):
    data = read(path)
    if not isinstance(data, dict) or set(data) - {"framework_version", "profiles", "flags", "rules"}:
        raise ValueError("Invalid project config object or unknown configuration field")
    if data.get("framework_version") != version:
        raise ValueError(f"framework_version must match checkout VERSION {version}")
    profiles = string_list(data.get("profiles"), "profiles", required=True)
    flags = string_list(data.get("flags", []), "flags")
    rules = data.get("rules", [])
    if not isinstance(rules, list):
        raise ValueError("rules: expected an array")
    used = set()
    for rule in rules:
        if not isinstance(rule, dict) or set(rule) != {"id", "text", "playbooks"}:
            raise ValueError("Each rule requires id, text and playbooks")
        ident = rule["id"]
        if not isinstance(ident, str) or not re.fullmatch(r"PROJ-[A-Z0-9][A-Z0-9-]*", ident):
            raise ValueError("Invalid project rule ID; use PROJ- plus uppercase letters, digits or hyphens")
        if ident in used:
            raise ValueError(f"Duplicate project rule {ident}")
        used.add(ident)
        if not isinstance(rule["text"], str) or not rule["text"].strip():
            raise ValueError(f"{ident}: empty rule text")
        names = string_list(rule["playbooks"], f"{ident} playbooks", required=True)
        if set(names) - books.keys():
            raise ValueError(f"{ident}: unknown playbook")
    return profiles, flags, rules


def route(root, playbook, profiles, flags, *, project_config=None):
    books = index(records(root, "playbooks.json"))
    catalog = index(records(root, "methods-*.json"))
    variants = index(records(root, "profiles.json"))
    if project_config is not None:
        version = (root / "VERSION").read_text().strip()
        defaults, conditions, rules = project_settings(project_config, version, books)
        profiles = sorted(set(defaults).union(profiles))
        flags = sorted(set(conditions).union(flags))
    if set(flags) - FLAGS:
        raise ValueError("Unknown condition")
    if playbook not in books or not profiles or any(p not in variants for p in profiles):
        raise ValueError("Select a known playbook and at least one known profile")
    flow = books[playbook]
    required = set()
    for name in profiles:
        p = variants[name]
        required.update(p["must"])
        required.update(k for k, flag in p["conditional"].items() if flag in flags)
    topics = flow["methods"]
    result = dict(playbook=playbook, skill=flow["skill"], first_read=catalog[topics[0]]["path"],
                steps=flow["steps"], decision=flow["decision"], output=flow["output"], done=flow["done"],
                task_methods=topics, prerequisite_order=dependencies(catalog, topics),
                project_required=sorted(required), deferred_context=sorted(required-set(topics)))

    if playbook in EXPERIMENTAL_ROUTES or "experimental_outcome_quality" in flags or "experimental_runtime" in flags:
        result["outcome_quality"] = {
            "status": "experimental", "protocol": "foundations/outcome-quality.md",
            "gate": "scripts/quality_gate.py", "step": "scripts/quality_step.py", "templates": "templates/outcome-quality",
            "pilot": "research/verification/outcome-quality-pilot.md",
            "apply": "L2/L3; L0/L1 local acceptance; preserve existing risk obligations",
        }
    if playbook in RUNTIME_ROUTES or "experimental_runtime" in flags:
        result["runtime"] = {
            "status": "experimental", "protocol": "foundations/runtime-knowledge.md",
            "planner": "scripts/runtime_planner.py", "runner": "scripts/runtime.py",
            "knowledge": "scripts/knowledge_store.py", "context": "scripts/context_engine.py",
            "decisions": "scripts/decision_engine.py", "evaluation": "scripts/evaluation_policy.py",
            "evolution": "scripts/evolution.py", "templates": "templates/runtime-knowledge",
            "apply": "trusted coordinator; no automatic execution or migration",
        }
    if project_config is not None:
        result.update(framework_version=version, profiles=profiles, flags=flags,
                      project_rules=[rule for rule in rules if playbook in rule["playbooks"]])
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("playbook")
    p.add_argument("--profile", action="append", default=[])
    p.add_argument("--project-config", type=Path, help="Use a versioned project JSON file")
    p.add_argument("--flag", action="append", choices=sorted(FLAGS), default=[])
    a = p.parse_args()
    try:
        print(json.dumps(route(ROOT, a.playbook, a.profile, a.flag, project_config=a.project_config), ensure_ascii=False, indent=2))
    except (OSError, ValueError) as e:
        p.exit(2, str(e)+"\n")
