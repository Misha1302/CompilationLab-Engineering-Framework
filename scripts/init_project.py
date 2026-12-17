"""Install CompilationLab into one project; standard library + Git, no global changes."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from library import ROOT, read
from route import route

URL = "https://github.com/Misha1302/CompilationLab-Engineering-Framework.git"
BEGIN = b"<!-- compilationlab:begin -->"
END = b"<!-- compilationlab:end -->"


def git(root, *args):
    p = subprocess.run(["git", "-C", str(root), *args], capture_output=True,
                       text=True, encoding="utf-8", errors="replace", check=False)
    if p.returncode:
        raise ValueError(f"Git {args[0]}: {p.stderr.strip()}")
    return p.stdout.strip()


def sha(root):
    if Path(git(root, "rev-parse", "--show-toplevel")).resolve() != root.resolve():
        raise ValueError(f"Not a standalone Git checkout: {root}")
    result = git(root, "rev-parse", "HEAD")
    if not re.fullmatch(r"[0-9a-f]{40}", result):
        raise ValueError("Expected a complete Git commit SHA")
    if git(root, "status", "--porcelain", "--untracked-files=normal"):
        raise ValueError(f"Framework checkout must be clean: {root}")
    return result


def safe(project, relative):
    path = project
    for part in Path(relative).parts:
        path = path / part
        if path.is_symlink():
            raise ValueError(f"Refusing symbolic link: {path}")
    return path


def existing(path):
    if not path.exists():
        return None
    if not path.is_file():
        raise ValueError(f"Expected regular file: {path}")
    return path.read_bytes()


def json_bytes(data):
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()


def agent_file(old, block):
    old = old or b""
    old.decode("utf-8-sig")  # Do not silently corrupt non-UTF-8 instructions.
    if BEGIN in old or END in old:
        if old.count(BEGIN) != 1 or old.count(END) != 1 or block not in old:
            raise ValueError("Existing CompilationLab instruction block differs; review manually")
        return old
    # Put the compact instructions first, keeping the prior document byte-for-byte.
    bom = b"\xef\xbb\xbf" if old.startswith(b"\xef\xbb\xbf") else b""
    return bom + block + b"\n\n" + old[len(bom):]


def replace(path, data):
    # Preserve file permissions if replacing an existing regular file.
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(data)
            handle.close()
            temp.chmod(mode)
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


CLIENTS = {"codex": ".agents", "opencode": ".agents", "claude": ".claude", "gemini": ".agents"}
CLIENT_CONFIG = ".engineering/clients.json"


def client_settings(project):
    path = safe(project, CLIENT_CONFIG)
    if not path.exists():
        return []
    names = read(path)
    if not isinstance(names, list) or not all(isinstance(n, str) and n in CLIENTS for n in names):
        raise ValueError(f"Invalid {CLIENT_CONFIG}")
    return names


def native_files(project, source, clients):
    """Render ordinary files so Git clones work without symlink privileges."""
    files = {}
    if not clients:
        return files, []
    names = []
    folders = sorted({CLIENTS[c] for c in clients})
    for item in read(source / "registry/skills.json"):
        name = item["id"]
        if not re.fullmatch("[a-z0-9-]+", name) or name in names:
            raise ValueError(f"Invalid skill ID: {name}")
        names.append(name)
        body = safe(source, f"skills/{name}/SKILL.md").read_text(encoding="utf-8")
        if not re.search(rf"^name: {re.escape(name)}$", body, re.M):
            raise ValueError(f"Skill metadata mismatch: {name}")
        body = body.replace("](../../", "](../../../.engineering/framework/")
        for folder in folders:
            path = safe(project, f"{folder}/skills/{name}/SKILL.md")
            files[path] = body.encode()
    if not names:
        raise ValueError("Empty skill catalog")
    return files, names


def install(project, source=ROOT, profiles=None, flags=None, mode="apply", clients=None):
    project, source = project.resolve(), source.resolve()
    if not project.is_dir():
        raise ValueError("Target project directory must exist")
    if project == source or project.is_relative_to(source):
        raise ValueError("Target must not be the framework or its child")
    # Explicit project directory is the scope; do not silently install into a subdirectory.
    p = subprocess.run(["git", "-C", str(project), "rev-parse", "--show-toplevel"],
                       capture_output=True, text=True, check=False)
    if p.returncode == 0 and Path(p.stdout.strip()).resolve() != project:
        raise ValueError("Use the root of the target Git repository")
    commit = sha(source)
    version = (source / "VERSION").read_text(encoding="utf-8").strip()
    base = safe(project, ".engineering")
    if base.exists() and not base.is_dir():
        raise ValueError(".engineering must be a directory")
    checkout = safe(project, ".engineering/framework")
    lock_path = safe(project, ".engineering/lock.json")
    config_path = safe(project, ".engineering/project.json")
    ignore = safe(project, ".engineering/.gitignore")
    agents = safe(project, "AGENTS.md")
    override = safe(project, "AGENTS.override.md")
    lock = {"repository": URL, "commit": commit, "framework_version": version}
    policy_path = safe(project, ".engineering/auto-update.json")
    old_lock = existing(lock_path)
    if old_lock is not None and read(lock_path) != lock:
        raise ValueError("Existing lock differs; use the pinned checkout or review an explicit upgrade")
    if checkout.exists():
        if old_lock is None or not checkout.is_dir() or sha(checkout) != commit:
            raise ValueError("Existing framework is not the locked checkout; no changes made")
    block = (source / "templates/agent-bootstrap.md").read_bytes().strip()
    if not block.startswith(BEGIN) or not block.endswith(END):
        raise ValueError("Invalid managed instruction template")

    current = existing(config_path)
    if current is None:
        config = {"framework_version": version, "profiles": profiles or ["standard-product"],
                  "flags": flags or [], "rules": []}
        current = json_bytes(config)
        # Validate before touching the target project.
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "project.json"
            path.write_bytes(current)
            route(source, "feature", [], [], project_config=path)
    else:
        config = read(config_path)
        route(source, "feature", [], [], project_config=config_path)
        if profiles is not None and set(profiles) != set(config["profiles"]):
            raise ValueError("Existing profiles differ; edit project.json explicitly")
        if flags is not None and set(flags) != set(config.get("flags", [])):
            raise ValueError("Existing flags differ; edit project.json explicitly")
    old_ignore = existing(ignore) or b""
    ignore_data = old_ignore
    if not old_ignore.splitlines() or old_ignore.splitlines()[-1] != b"/framework/":
        ignore_data = old_ignore + (b"\n" if old_ignore and not old_ignore.endswith(b"\n") else b"") + b"/framework/\n"
    desired = {lock_path: old_lock if old_lock is not None else json_bytes(lock),
               config_path: current, ignore: ignore_data,
               agents: agent_file(existing(agents), block)}
    # New installations follow main at the start of agent tasks. Existing installations
    # without a policy remain pinned until explicitly migrated with update_project.py.
    old_policy = existing(policy_path)
    if old_policy is not None:
        policy = read(policy_path)
        if not isinstance(policy, dict) or set(policy) != {"enabled"} or type(policy["enabled"]) is not bool:
            raise ValueError("Invalid auto-update policy")
    elif old_lock is None:
        desired[policy_path] = json_bytes({"enabled": True})
    if override.exists():
        desired[override] = agent_file(existing(override), block)
    selected = set(client_settings(project))
    for client in clients or []:
        if client == "all":
            selected.update(CLIENTS)
        elif client in CLIENTS:
            selected.add(client)
        else:
            raise ValueError(f"Unknown client: {client}")
    native, names = native_files(project, source, selected)
    if selected:
        desired[safe(project, CLIENT_CONFIG)] = json_bytes(sorted(selected))
        for client, filename in (("claude", "CLAUDE.md"), ("gemini", "GEMINI.md")):
            if client in selected:
                path = safe(project, filename)
                previous = existing(path) or b""
                if not re.search(rb"(?m)^@(?:\./)?AGENTS\.md[ \t]*\r?$", previous):
                    desired[path] = agent_file(previous, BEGIN + b"\n@AGENTS.md\n" + END)
        for path, data in native.items():
            current = existing(path)
            if current is not None and current.replace(b"\r\n", b"\n") != data:
                raise ValueError(f"Conflicting skill, local content preserved: {path}")
            desired[path] = current if current is not None else data
    changes = {path: (existing(path), data) for path, data in desired.items()
               if existing(path) != data}
    missing = not checkout.exists()
    result = {"commit": commit, "version": version, "profiles": config["profiles"],
              "flags": config.get("flags", []), "clone_required": missing,
              "files_to_write": [str(p.relative_to(project)) for p in changes],
              "mode": mode, "clients": sorted(selected), "skills": names,
              "client_discovery": "NOT_RUN", "model_invocation": "NOT_RUN"}
    if mode == "check":
        if missing or changes:
            raise ValueError("Not ready: " + json.dumps(result, ensure_ascii=False))
        return result
    if mode == "dry-run":
        return result

    base_existed = base.exists()
    base.mkdir(exist_ok=True)
    created = False
    written = []
    directories = []
    try:
        if missing:
            with tempfile.TemporaryDirectory(prefix=".install-", dir=base) as temp:
                staging = Path(temp) / "framework"
                git(base, "clone", "--no-hardlinks", "--no-checkout", str(source), str(staging))
                git(staging, "checkout", "--detach", commit)
                git(staging, "remote", "set-url", "origin", URL)
                if sha(staging) != commit:
                    raise ValueError("Cloned commit does not match pin")
                staging.rename(checkout)
                created = True
        for path, (old, data) in changes.items():
            for parent in reversed(path.parents):
                if parent.is_relative_to(project) and not parent.exists():
                    parent.mkdir()
                    directories.append(parent)
            replace(path, data)
            written.append((path, old))
        install(project, checkout, mode="check")
    except (OSError, ValueError):
        for path, old in reversed(written):
            if old is None:
                path.unlink()
            else:
                replace(path, old)
        for directory in reversed(directories):
            if not any(directory.iterdir()):
                directory.rmdir()
        if created:
            shutil.rmtree(checkout)
        if not base_existed and not any(base.iterdir()):
            base.rmdir()
        raise
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--project", type=Path, default=Path.cwd())
    p.add_argument("--client", choices=[*CLIENTS, "all"], action="append",
                   help="Enable native project skills for one or more clients")
    p.add_argument("--profile", action="append")
    p.add_argument("--flag", action="append")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--check", action="store_true")
    a = p.parse_args()
    try:
        result = install(a.project, clients=a.client, profiles=a.profile, flags=a.flag,
                         mode="check" if a.check else "dry-run" if a.dry_run else "apply")
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, ValueError) as e:
        p.exit(2, str(e) + "\n")
