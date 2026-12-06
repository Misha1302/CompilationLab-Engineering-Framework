"""Run a coordinator-configured next phase only after its preceding outcome gate passes.

This is a process guard, not a sandbox. Keep the executable, action, digests and
workspace permissions under the trusted coordinator, not the candidate author.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from quality_gate import evaluate

PREREQUISITES = {"semantics":"G0", "concept":"G1", "implement":"G2",
                 "verify":"G3", "accept":"G4", "release":"G5"}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,required=True)
    p.add_argument("--plan",type=Path,required=True)
    p.add_argument("--report",type=Path,required=True)
    p.add_argument("--approvals",type=Path,required=True)
    p.add_argument("--approved-plan-sha256",required=True)
    p.add_argument("--approved-receipts-sha256",required=True)
    p.add_argument("--action",choices=PREREQUISITES,required=True)
    p.add_argument("command",nargs=argparse.REMAINDER)
    a=p.parse_args()
    command=a.command[1:] if a.command and a.command[0]=="--" else a.command
    if not command:
        p.error("coordinator-configured command required after --")
    try:
        result=evaluate(a.root,a.plan,a.report,a.approvals,PREREQUISITES[a.action],
                        a.approved_plan_sha256,a.approved_receipts_sha256)
    except (OSError,ValueError,TypeError,KeyError,RuntimeError) as e:
        print(json.dumps({"executed":False,"error":str(e)},ensure_ascii=False),flush=True)
        return 2
    print(json.dumps({"action":a.action,"gate":result},ensure_ascii=False),flush=True)
    if not result["pass"]:
        return 1
    try:
        # shell=False, no command sourced from the candidate's JSON. The caller
        # must provide a fixed trusted command and prevent mutation/races.
        return subprocess.run(command,cwd=a.root,check=False).returncode
    except OSError as e:
        print(f"action failed to start: {e}",file=sys.stderr)
        return 2
if __name__=="__main__":
    sys.exit(main())
