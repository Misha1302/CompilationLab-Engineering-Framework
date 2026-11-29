"""Link selected official-format skills into one explicitly selected project checkout."""
import argparse
from pathlib import Path
import re
from library import ROOT, confined, index, records


def install(project, names, apply=False):
    catalog = index(records(ROOT, "skills.json"))
    if not project.is_dir():
        raise ValueError("Target project directory must exist")
    # Nested links may point outside the project; refuse before creating any directories.
    base = confined(project, ".agents/skills")
    plan = {}
    for name in dict.fromkeys(names):
        if not re.fullmatch("[a-z0-9-]+", name) or name not in catalog:
            raise ValueError(f"Unknown skill {name}")
        target = ROOT / "skills" / name
        link = base / name
        if not (target / "SKILL.md").is_file():
            raise ValueError(f"Missing source {name}")
        if link.is_symlink() and link.resolve() == target.resolve():
            continue
        if link.exists() or link.is_symlink():
            raise ValueError(f"Existing entry conflicts: {link}")
        plan[link] = target
    if apply and plan:
        base.mkdir(parents=True, exist_ok=True)
        created = []
        try:
            for link, target in plan.items():
                link.symlink_to(target, target_is_directory=True)
                created.append((link, target))
        except OSError:
            for link, target in reversed(created):
                if link.is_symlink() and link.resolve() == target.resolve():
                    link.unlink()
            raise
    return plan


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("project", type=Path)
    p.add_argument("skills", nargs="+")
    p.add_argument("--apply", action="store_true")
    a = p.parse_args()
    try:
        for link, target in install(a.project.resolve(), a.skills, a.apply).items():
            print(link, "->", target)
    except (OSError, ValueError) as e:
        p.exit(2, str(e)+"\n")
