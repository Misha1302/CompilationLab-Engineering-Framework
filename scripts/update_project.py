"""Update one installed framework and its skills from the trusted upstream main."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from init_project import client_settings, native_files, BEGIN, END, URL, existing, git, install, json_bytes, replace, safe, sha
from library import read

POLICY = ".engineering/auto-update.json"


def policy(project):
    path = safe(project, POLICY)
    if existing(path) is None:
        return False
    data = read(path)
    if not isinstance(data, dict) or set(data) != {"enabled"} or type(data["enabled"]) is not bool:
        raise ValueError("Invalid auto-update policy; expected an enabled boolean")
    return data["enabled"]


def managed_block(data, before, after):
    if (data is None or data.count(BEGIN) != 1 or data.count(END) != 1
            or before not in data):
        raise ValueError("Locally modified managed instructions; review manually")
    if not after.startswith(BEGIN) or not after.endswith(END):
        raise ValueError("Invalid new managed instruction template")
    return data.replace(before, after, 1)


def version_tuple(value):
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", value):
        raise ValueError("Expected a stable semantic version")
    return tuple(map(int, value.split(".")))


def fetch(checkout, remote):
    # Explicit trusted URL, not a possibly edited origin or tracking branch.
    try:
        p = subprocess.run(
            ["git", "-C", str(checkout), "fetch", "--no-tags",
             "--no-recurse-submodules", remote, "refs/heads/main"],
            capture_output=True, text=True, timeout=30,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}, check=False,
        )
    except subprocess.TimeoutExpired as e:
        raise ConnectionError("Fetch timed out; pinned version retained") from e
    if p.returncode:
        raise ConnectionError("Fetch failed; pinned version retained: " + p.stderr.strip())
    return git(checkout, "rev-parse", "FETCH_HEAD")


def native_links(project, checkout, candidate):
    # Do not change any user-owned links, only verify existing managed targets.
    for folder in (".agents/skills", ".claude/skills"):
        base = safe(project, folder)
        if not base.exists():
            continue
        if not base.is_dir():
            raise ValueError(f"Expected skills directory: {base}")
        for link in base.iterdir():
            if not link.is_symlink():
                continue
            target = link.resolve()
            if target.is_relative_to(checkout / "skills"):
                relative = target.relative_to(checkout)
                if not (candidate / relative / "SKILL.md").is_file():
                    raise ValueError(f"Update would remove linked skill: {link}")


def run_candidate_check(project, checkout):
    p = subprocess.run(
        [sys.executable, str(checkout / "scripts/init_project.py"),
         "--project", str(project), "--check"],
        cwd=project, capture_output=True, text=True, timeout=60, check=False,
    )
    if p.returncode:
        raise ValueError("Updated installation check failed: " + p.stderr.strip())


def update(project, mode="auto", remote=URL):
    project = project.resolve()
    if mode not in ("auto", "enable", "disable"):
        raise ValueError("Unknown update mode")
    if mode == "auto" and not policy(project):
        return {"status": "disabled"}
    checkout = safe(project, ".engineering/framework")
    lock_path = safe(project, ".engineering/lock.json")
    config_path = safe(project, ".engineering/project.json")
    policy_path = safe(project, POLICY)
    mutex = safe(project, ".engineering/.update-lock")
    if not checkout.is_dir() or not lock_path.is_file():
        raise ValueError("Restore the exact pinned framework before updating")
    try:
        mutex.mkdir()
    except FileExistsError as e:
        raise ValueError("Another update or interrupted update exists; inspect .engineering/.update-lock") from e
    retain_mutex = False
    try:
        # Validate ownership, pin, clean checkout, project configuration and old instructions.
        install(project, checkout, mode="check")
        old_lock = read(lock_path)
        old = old_lock["commit"]
        old_version = old_lock["framework_version"]
        if mode == "disable":
            replace(policy_path, json_bytes({"enabled": False}))
            return {"status": "disabled", "commit": old}
        try:
            new = fetch(checkout, remote)
        except ConnectionError as e:
            if mode == "enable":
                raise ValueError(str(e)) from e
            return {"status": "offline", "commit": old, "reason": str(e)}
        if new == old:
            if mode == "enable":
                replace(policy_path, json_bytes({"enabled": True}))
            return {"status": "current", "commit": old}
        if git(checkout, "merge-base", old, new) != old:
            raise ValueError("Upstream is not a fast-forward of the pin; manual review required")

        with tempfile.TemporaryDirectory(prefix="compilationlab-update-") as temp:
            candidate = Path(temp) / "framework"
            git(checkout, "clone", "--no-hardlinks", "--no-checkout", str(checkout), str(candidate))
            # FETCH_HEAD need not be reachable from an advertised branch in the clone.
            git(candidate, "fetch", "--no-tags", str(checkout), new)
            git(candidate, "checkout", "--detach", new)
            if sha(candidate) != new:
                raise ValueError("Candidate SHA does not match fetched commit")
            version = (candidate / "VERSION").read_text(encoding="utf-8").strip()
            old_v, new_v = version_tuple(old_version), version_tuple(version)
            if new_v[0] != old_v[0] or new_v < old_v:
                raise ValueError("Incompatible framework version; manual migration required")
            old_block = (checkout / "templates/agent-bootstrap.md").read_bytes().strip()
            new_block = (candidate / "templates/agent-bootstrap.md").read_bytes().strip()
            desired = {
                lock_path: json_bytes({**old_lock, "commit": new, "framework_version": version}),
            }
            if version != old_version:
                config = read(config_path)
                config["framework_version"] = version
                desired[config_path] = json_bytes(config)
            for relative in ("AGENTS.md", "AGENTS.override.md"):
                path = safe(project, relative)
                if path.exists() or relative == "AGENTS.md":
                    desired[path] = managed_block(existing(path), old_block, new_block)
            if mode == "enable":
                desired[policy_path] = json_bytes({"enabled": True})
            clients = client_settings(project)
            if clients:
                before_files, _ = native_files(project, checkout, clients)
                after_files, _ = native_files(project, candidate, clients)
                if before_files.keys() != after_files.keys():
                    raise ValueError("Skill catalog changed; review native installation manually")
                for path, data in after_files.items():
                    if data != before_files[path]:
                        desired[path] = data
            native_links(project, checkout, candidate)
            changes = {p: (existing(p), v) for p, v in desired.items() if existing(p) != v}

            # Stage and validate the new version before changing the project pin.
            staged_config = Path(temp) / "project.json"
            staged_config.write_bytes(desired.get(config_path, config_path.read_bytes()))
            p = subprocess.run(
                [sys.executable, str(candidate / "scripts/route.py"), "feature",
                 "--project-config", str(staged_config)],
                cwd=candidate, capture_output=True, text=True, timeout=60, check=False,
            )
            if p.returncode:
                raise ValueError("Candidate configuration rejected: " + p.stderr.strip())
            if sha(checkout) != old or any(existing(p) != before for p, (before, _) in changes.items()):
                raise ValueError("Installation changed during update; retry separately")

            # A crash leaves the marker with both SHAs; never guess a recovery.
            (mutex / "transaction.json").write_bytes(json_bytes({"before": old, "after": new}))
            written = []
            switched = False
            try:
                git(checkout, "checkout", "--detach", "--no-overwrite-ignore", new)
                switched = True
                for path, (before, after) in changes.items():
                    replace(path, after)
                    written.append((path, before))
                run_candidate_check(project, checkout)
                if sha(checkout) != new:
                    raise ValueError("Post-update SHA mismatch")
            except (OSError, ValueError, subprocess.SubprocessError, KeyboardInterrupt) as error:
                try:
                    for path, before in reversed(written):
                        if before is None:
                            path.unlink()
                        else:
                            replace(path, before)
                    if switched:
                        git(checkout, "checkout", "--detach", "--no-overwrite-ignore", old)
                    install(project, checkout, mode="check")
                except (OSError, ValueError, subprocess.SubprocessError) as rollback_error:
                    retain_mutex = True
                    raise ValueError(f"Update and rollback failed; inspect {mutex}: {rollback_error}") from error
                raise
            return {"status": "updated", "before": old, "commit": new, "version": version,
                    "files_changed": [str(p.relative_to(project)) for p in changes]}
    finally:
        if not retain_mutex:
            (mutex / "transaction.json").unlink(missing_ok=True)
            mutex.rmdir()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--project", type=Path, default=Path.cwd())
    modes = p.add_mutually_exclusive_group(required=True)
    modes.add_argument("--auto", action="store_true")
    modes.add_argument("--enable", action="store_true")
    modes.add_argument("--disable", action="store_true")
    a = p.parse_args()
    try:
        print(json.dumps(update(a.project, "enable" if a.enable else "disable" if a.disable else "auto"),
                         ensure_ascii=False, indent=2))
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        p.exit(2, str(e) + "\n")
