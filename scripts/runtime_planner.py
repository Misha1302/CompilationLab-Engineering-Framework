"""Build an explicit, unapproved task/role proposal from the canonical route and evidence.

The coordinator supplies task classification and measured policies; this is not
a semantic classifier, approval service, or executable manifest generator.
"""
import argparse
import json
from pathlib import Path
import sys
from context_engine import fields, require, read_pinned, nonempty
from evaluation_policy import route_model
from route import route
from library import ROOT, index, records, strings

# Role scheduling is conservative; independent identities must be assigned later.
L2_COMMON = [
    ("brief","coordinator","outcome-contract"),
    ("semantics","researcher","claims"),
    ("semantics","strategist","argument"),
    ("semantics","verifier","counterexamples"),
    ("concept","designer","alternatives"),
    ("concept","verifier","concept-review"),
    ("implement","author","artifact"),
    ("verify","cold-reader","blind-task"),
    ("verify","evaluator","compare-observation-oracle"),
    ("verify","verifier","technical-and-claims"),
    ("accept","release-auditor","acceptance-review"),
]
VISUAL_ROUTES={"presentation","visual-design","ux-audit"}
def propose(root, request, registry=None):
    fields(request,("task","playbook","profiles","flags","level","role_policies"),"planning request")
    nonempty(request["task"],"task")
    require(request["level"] in {"L0","L1","L2","L3"},"invalid level")
    require(isinstance(request["role_policies"],dict),"role policies must be map")
    selected=route(root,request["playbook"],request["profiles"],request["flags"])
    level=request["level"]
    schedule=[("brief","author","local-change"),("verify","verifier","local-check")] if level in {"L0","L1"} else list(L2_COMMON)
    if level in {"L2","L3"} and request["playbook"] in VISUAL_ROUTES:
        schedule.insert(-1,("verify","designer","visual-diagnostics"))
        schedule.insert(-1,("verify","verifier","independent-visual-review"))
    if level=="L3":schedule.insert(-1,("verify","verifier","critical-risk"))
    rows=[]
    for phase,role,task in schedule:
        decision=None
        if registry is not None and role in request["role_policies"]:
            decision=route_model(registry,request["role_policies"][role])
        rows.append({"phase":phase,"role":role,"job":task,"model":decision["selected"] if decision else None,
                     "model_status":"QUALIFIED" if decision and decision["selected"] else "UNASSIGNED",
                     "requires_separate_principal":role in {"cold-reader","verifier","evaluator","release-auditor"},
                     "context_policy":"BLIND" if role=="cold-reader" else "ROLE_SCOPED"})
    return {"status":"PROPOSED","route":selected,"level":level,"jobs":rows,
            "unassigned":sum(r["model_status"]=="UNASSIGNED" for r in rows),
            "note":"Coordinator validates classification, concrete dependencies, principal/session identities, local-vs-model adapters, quotas and gates. No publication or model calls authorized."}
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--request",type=Path,required=True);p.add_argument("--request-sha256",required=True)
    p.add_argument("--registry",type=Path);p.add_argument("--registry-sha256")
    a=p.parse_args()
    try:
        require((a.registry is None)==(a.registry_sha256 is None),"registry and digest must be paired")
        result=propose(ROOT,read_pinned(a.request,a.request_sha256),read_pinned(a.registry,a.registry_sha256) if a.registry else None)
    except (OSError,ValueError,TypeError,KeyError,RuntimeError) as e:
        print(json.dumps({"error":str(e)},ensure_ascii=False));return 2
    print(json.dumps(result,ensure_ascii=False,indent=2));return 0
if __name__=="__main__":sys.exit(main())
