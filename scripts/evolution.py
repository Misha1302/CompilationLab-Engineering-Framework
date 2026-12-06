"""Screen a proposed methodology change against an independently frozen trial.

Never edits methodology, raises a permission, or interprets a pilot as population proof.
"""
import argparse
import json
import math
from pathlib import Path
import sys
from context_engine import fields, require, integer, nonempty, read_pinned, hash_value

def finite(x,label):
    require(type(x) in (int,float) and math.isfinite(x) and x>=0,label+" invalid")
    return x

def evaluate(proposal,summary,policy):
    fields(proposal,("schema","id","base_version","candidate_version","problem","change","falsifier","rollback","revisit_when"),"proposal")
    require(type(proposal["schema"]) is int and proposal["schema"]==1,"proposal schema")
    for k in ("id","base_version","candidate_version","problem","change","falsifier","rollback","revisit_when"):
        nonempty(proposal[k],k)
    require(proposal["base_version"]!=proposal["candidate_version"],"candidate not changed")
    fields(policy,("min_tasks","min_acceptance_delta","max_false_ready","max_critical_unmet","max_cost_ratio","max_human_ratio"),"evolution policy")
    integer(policy["min_tasks"],"min tasks",1)
    for k in ("min_acceptance_delta","max_false_ready","max_critical_unmet"):integer(policy[k],k)
    for k in ("max_cost_ratio","max_human_ratio"):finite(policy[k],k)
    require(summary["versions"]["current"]==proposal["base_version"] and
            summary["versions"]["experimental"]==proposal["candidate_version"],"trial version mismatch")
    arms=summary["arms"]
    require(isinstance(arms,dict) and set(arms)=={"baseline","current","experimental"},"missing comparison arm")
    unknown=[];fail=[];measurements={}
    if summary["set_kind"]!="holdout":unknown.append("open development set is not independent holdout")
    n=arms["experimental"]["assigned"]
    integer(n,"assigned",1)
    if n<policy["min_tasks"]:unknown.append("insufficient assigned tasks")
    for a,r in arms.items():
        require(r["assigned"]==n,"arm denominator mismatch")
        for key in ("accepted","false_ready","final_reviewed","critical_unmet_reviewed"):
            integer(r[key],a+" "+key)
        require(r["accepted"]<=r["final_reviewed"]<=n and r["false_ready"]<=n,"impossible counts")
        if r["final_reviewed"]<n:unknown.append(a+" incomplete final review")
    exp=arms["experimental"]
    if exp["false_ready"]>policy["max_false_ready"]:fail.append("false-ready above limit")
    if exp["critical_unmet_reviewed"]>policy["max_critical_unmet"]:fail.append("critical unmet above limit")
    for name in ("baseline","current"):
        other=arms[name]
        delta=exp["accepted"]-other["accepted"]
        if delta<policy["min_acceptance_delta"]:fail.append("acceptance delta against "+name)
        ratios={}
        for metric,limit in (("cost_per_accepted_micros","max_cost_ratio"),("human_seconds","max_human_ratio")):
            if metric=="human_seconds":
                x=exp["totals"][metric];y=other["totals"][metric]
                x=x/exp["accepted"] if x is not None and exp["accepted"] else None
                y=y/other["accepted"] if y is not None and other["accepted"] else None
            else:x=exp[metric];y=other[metric]
            if x is None or y is None:
                unknown.append(metric+" unknown against "+name);ratios[metric]=None
            else:
                finite(x,metric);finite(y,metric)
                if x>y*policy[limit]:fail.append(metric+" ratio against "+name)
                ratios[metric]=x/y if y else (0 if x==0 else None)
        measurements[name]={"accepted_delta":delta,"ratios":ratios}
    state="REJECTED_BY_POLICY" if fail else "INSUFFICIENT_EVIDENCE" if unknown else "REVIEW_READY"
    return {"proposal":proposal["id"],"state":state,"failures":fail,"unknown":unknown,
            "measurements":measurements,"note":"descriptive policy screening only; independent owner review, migration and rollback required; no rules changed"}
def main():
    p=argparse.ArgumentParser(description=__doc__)
    for k in ("proposal","summary","policy"):p.add_argument("--"+k,type=Path,required=True);p.add_argument("--"+k+"-sha256",required=True)
    a=p.parse_args()
    try:
        result=evaluate(read_pinned(a.proposal,a.proposal_sha256),read_pinned(a.summary,a.summary_sha256),
                        read_pinned(a.policy,a.policy_sha256))
    except (OSError,ValueError,TypeError,KeyError,RuntimeError) as e:
        print(json.dumps({"error":str(e)},ensure_ascii=False));return 2
    print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
    return 0 if result["state"]=="REVIEW_READY" else 1
if __name__=="__main__":sys.exit(main())
