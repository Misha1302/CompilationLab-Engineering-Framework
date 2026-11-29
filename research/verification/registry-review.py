"""Run the public checker in a disposable copy before and after removing owner-mandated records."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]


def check(workspace):
    exits = []
    for script, args in (('catalog', []), ('catalog', ['--check']), ('check', [])):
        result = subprocess.run(
            [sys.executable, f'scripts/{script}.py', *args],
            cwd=workspace, text=True, capture_output=True, timeout=60,
        )
        exits.append(result.returncode)
    detail = result.stderr.strip().splitlines()[-1] if result.stderr.strip() else ''
    return exits, detail


def main():
    cases = []
    with tempfile.TemporaryDirectory() as temp:
        workspace = Path(temp) / 'framework'
        shutil.copytree(ROOT, workspace, ignore=shutil.ignore_patterns('.git', '__pycache__', '.venv'))
        exits, detail = check(workspace)
        cases.append({'removed': None, 'exits': exits, 'expected': [0, 0, 0], 'reason': detail})
        for name, record in (('profiles', 'mission-critical'), ('playbooks', 'modernize'), ('requirements', 'OWN-021')):
            path = workspace / 'registry' / (name + '.json')
            original = path.read_bytes()
            rows = json.loads(original)
            remaining = [row for row in rows if row['id'] != record]
            if len(remaining) != len(rows) - 1:
                raise ValueError(f'Missing review fixture {record}')
            path.write_text(json.dumps(remaining))
            exits, detail = check(workspace)
            cases.append({'removed': record, 'exits': exits, 'expected': [0, 0, 1], 'reason': detail})
            path.write_bytes(original)
    passed = all(c['exits'] == c['expected'] and (c['removed'] is None or c['removed'] in c['reason']) for c in cases)
    print(json.dumps({
        'scope': 'independent CLI review in an isolated copy, including rebuilt catalog',
        'checker_sha256': hashlib.sha256((ROOT / 'scripts/check.py').read_bytes()).hexdigest(),
        'cases': cases, 'status': 'PASS' if passed else 'FAIL',
    }, indent=2))
    return int(not passed)


if __name__ == '__main__':
    sys.exit(main())
