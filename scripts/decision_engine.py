"""Evidence-based option screening; no arbitrary weighted sums or inferred approval."""
import argparse
from datetime import date
import json
import math
from pathlib import Path
import sys
from context_engine import fields, require, ident, integer, nonempty, hash_value, read_pinned, safe, filehash

def number(x,label):
    require(type(x) in {int,float} and math.isfinite(x),label+" must be a finite number")
    return x

def assess(plan, observations, root):
    fields(plan,("schema","id","question","owner","reversibility","non_goals","assumptions","revisit_when","options","constraints","objectives"),"decision plan")
    require(type(plan["schema"]) is int and plan["schema"]==1,"schema")
    ident(plan["id"],"decision id")
    for k in ("question","owner","revisit_when"):nonempty(plan[k],k)
    require(plan["reversibility"] in {"LOW","MEDIUM","HIGH","CRITICAL"},"reversibility")
    for k in ("non_goals","assumptions"):
        require(isinstance(plan[k],list) and all(isinstance(x,str) and x.strip() for x in plan[k]),k)
    options={}
    require(isinstance(plan["options"],list),"options")
    for o in plan["options"]:
        fields(o,("id","description","baseline","falsifier","rollback"),"option")
        k=ident(o["id"],"option");require(k not in options,"duplicate option")
        require(type(o["baseline"]) is bool,"baseline flag")
        for f in ("description","falsifier","rollback"):nonempty(o[f],f)
        options[k]=o
    require(len(options)>=2 and sum(o["baseline"] for o in options.values())==1,"compare alternatives and exactly one status quo")
    criteria={}
    hard={}
    for c in plan["constraints"]:
        fields(c,("id","unit","op","threshold"),"constraint")
        k=ident(c["id"],"constraint");require(k not in criteria,"duplicate criterion")
        nonempty(c["unit"],"unit");require(c["op"] in {"<=",">=","=="},"invalid operator")
        number(c["threshold"],"threshold");hard[k]=criteria[k]=c
    objectives={}
    for c in plan["objectives"]:
        fields(c,("id","unit","direction"),"objective")
        k=ident(c["id"],"objective");require(k not in criteria,"duplicate criterion")
        nonempty(c["unit"],"unit");require(c["direction"] in {"min","max"},"invalid direction")
        objectives[k]=criteria[k]=c
    require(hard and objectives,"hard constraints and comparison objectives required")
    fields(observations,("schema","decision_id","plan_sha256","options"),"observations")
    require(type(observations["schema"]) is int and observations["schema"]==1 and observations["decision_id"]==plan["id"],"decision identity mismatch")
    hash_value(observations["plan_sha256"],"plan digest")
    require(isinstance(observations["options"],dict) and set(observations["options"])==set(options),"incomplete options")
    results={}
    for key,vals in observations["options"].items():
        require(isinstance(vals,dict) and set(vals)==set(criteria),"incomplete criteria")
        unknown=[];failed=[];known={}
        for k,v in vals.items():
            fields(v,("value","unit","evidence","kind","observation"),"measurement")
            require(v["unit"]==criteria[k]["unit"],"incomparable units")
            require(v["kind"] in {"OBSERVED","DERIVED","PROVEN","HYPOTHESIS","UNKNOWN"},"unknown evidence kind")
            nonempty(v["observation"],"observation")
            require(isinstance(v["evidence"],dict),"evidence map")
            if v["value"] is not None:number(v["value"],"value")
            trusted=v["value"] is not None and v["kind"] in {"OBSERVED","DERIVED","PROVEN"} and bool(v["evidence"])
            for rel,h in v["evidence"].items():
                hash_value(h,"evidence");require(filehash(safe(root,rel,exists=True))==h,"stale evidence")
            if not trusted:unknown.append(k);continue
            val=v["value"];known[k]=val
            if k in hard:
                op=hard[k]["op"];bound=hard[k]["threshold"]
                if not (val<=bound if op=="<=" else val>=bound if op==">=" else val==bound):failed.append(k)
        results[key]={"failed":failed,"unknown":unknown,"known":known}
    eligible=[k for k,r in results.items() if not r["failed"] and not r["unknown"]]
    def dominates(a,b):
        x=results[a]["known"];y=results[b]["known"]
        diffs=[(y[k]-x[k] if c["direction"]=="min" else x[k]-y[k]) for k,c in objectives.items()]
        return all(d>=0 for d in diffs) and any(d>0 for d in diffs)
    frontier=[a for a in eligible if not any(dominates(b,a) for b in eligible if b!=a)]
    unresolved=[k for k,r in results.items() if not r["failed"] and r["unknown"]]
    state="EXPERIMENT_REQUIRED" if unresolved else "BLOCKED" if not frontier else "OPTIONS_READY"
    return {"decision_id":plan["id"],"state":state,"options":results,"eligible":eligible,"pareto_frontier":frontier,
            "unresolved":unresolved,"revisit_when":plan["revisit_when"],
            "note":"screening, not authorization or automatic selection; preserve baseline, uncertainty and owner's tradeoff"}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for k in ("plan","observations","root"):p.add_argument("--"+k,type=Path,required=True)
    p.add_argument("--plan-sha256",required=True);p.add_argument("--observations-sha256",required=True)
    a=p.parse_args()
    try:
        plan=read_pinned(a.plan,a.plan_sha256);o=read_pinned(a.observations,a.observations_sha256)
        require(o["plan_sha256"]==a.plan_sha256,"observation plan mismatch")
        result=assess(plan,o,a.root)
    except (OSError,ValueError,TypeError,KeyError,RuntimeError) as e:
        print(json.dumps({"error":str(e)},ensure_ascii=False));return 2
    print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
    return 0 if result["state"]=="OPTIONS_READY" else 1
if __name__=="__main__":sys.exit(main())
