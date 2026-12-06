"""Reviewer calibration and measured model routing (offline, trusted data only)."""
import argparse
import json
import math
from pathlib import Path
import sys
from context_engine import fields, require, integer, nonempty, ident, hash_value, read_pinned
from library import strings

def lower_wilson(successes,n,z=1.959963984540054):
    if n==0:return None
    p=successes/n
    return (p+z*z/(2*n)-z*math.sqrt(p*(1-p)/n+z*z/(4*n*n)))/(1+z*z/n)

def upper_wilson(successes,n,z=1.959963984540054):
    if n==0:return None
    return 1-lower_wilson(n-successes,n,z)

def fraction(n,d):return n/d if d else None

def probability(value,label):
    require(type(value) in {int,float} and math.isfinite(value) and 0<=value<=1,label+" must be in [0,1]")
    return value

def calibrate(cases, reviews, policy):
    fields(cases,("schema","set_kind","task_class","cases"),"calibration cases")
    require(type(cases["schema"]) is int and cases["schema"]==1 and cases["set_kind"] in {"development","holdout"},"invalid calibration set")
    nonempty(cases["task_class"],"class")
    expected={}
    require(isinstance(cases["cases"],list) and cases["cases"],"no cases")
    for c in cases["cases"]:
        fields(c,("id","artifact_sha256","defect","critical"),"case")
        ident(c["id"],"case")
        require(c["id"] not in expected,"duplicate case")
        hash_value(c["artifact_sha256"],"artifact")
        require(type(c["defect"]) is bool and type(c["critical"]) is bool and (c["defect"] or not c["critical"]),"invalid defect label")
        expected[c["id"]]=c
    fields(reviews,("schema","task_class","reviewer","version","blind","cases_sha256","results"),"reviewer results")
    require(type(reviews["schema"]) is int and reviews["schema"]==1 and reviews["task_class"]==cases["task_class"],"review class mismatch")
    nonempty(reviews["reviewer"],"reviewer");nonempty(reviews["version"],"reviewer version")
    hash_value(reviews["cases_sha256"],"cases")
    require(type(reviews["blind"]) is bool,"blind flag")
    fields(policy,("min_positive","min_negative","min_sensitivity_lower","max_false_positive_upper","max_abstention","max_critical_misses"),"reviewer policy")
    for k in ("min_positive","min_negative"):integer(policy[k],k,1)
    integer(policy["max_critical_misses"],"max_critical_misses")
    for k in ("min_sensitivity_lower","max_false_positive_upper","max_abstention"):probability(policy[k],k)
    require(isinstance(reviews["results"],dict) and set(reviews["results"])==set(expected),"missing/unknown review case")
    tp=fp=tn=fn=unknown_pos=unknown_neg=critical_misses=0
    for key,c in expected.items():
        r=fields(reviews["results"][key],("artifact_sha256","verdict","observation"),"review")
        require(r["artifact_sha256"]==c["artifact_sha256"],"reviewed artifact mismatch")
        require(r["verdict"] in {"FOUND","CLEAR","UNKNOWN"},"invalid verdict")
        nonempty(r["observation"],"observation")
        if c["defect"]:
            if r["verdict"]=="FOUND":tp+=1
            elif r["verdict"]=="CLEAR":fn+=1
            else:unknown_pos+=1
            if c["critical"] and r["verdict"]!="FOUND":critical_misses+=1
        else:
            if r["verdict"]=="FOUND":fp+=1
            elif r["verdict"]=="CLEAR":tn+=1
            else:unknown_neg+=1
    pos=tp+fn+unknown_pos;neg=fp+tn+unknown_neg
    sensitivity=lower_wilson(tp,pos)
    # Treat unknown negatives as non-clear, conservatively for eligibility.
    fpr=upper_wilson(fp+unknown_neg,neg)
    abstention=(unknown_pos+unknown_neg)/(pos+neg)
    reasons=[]
    if cases["set_kind"]!="holdout":reasons.append("development set cannot qualify reviewer")
    if not reviews["blind"]:reasons.append("not blinded")
    if pos<policy["min_positive"] or neg<policy["min_negative"]:reasons.append("insufficient labelled cases")
    if sensitivity is None or sensitivity<policy["min_sensitivity_lower"]:reasons.append("sensitivity lower bound")
    if fpr is None or fpr>policy["max_false_positive_upper"]:reasons.append("false positive/abstention upper bound")
    if abstention>policy["max_abstention"]:reasons.append("abstention")
    if critical_misses>policy["max_critical_misses"]:reasons.append("critical defect missed or unconfirmed")
    return {"reviewer":reviews["reviewer"],"version":reviews["version"],"task_class":cases["task_class"],
            "counts":{"tp":tp,"fp":fp,"tn":tn,"fn":fn,"unknown_positive":unknown_pos,"unknown_negative":unknown_neg,
                      "positive":pos,"negative":neg,"critical_misses":critical_misses},
            "sensitivity":fraction(tp,pos),"false_positive_rate":fraction(fp,neg),"abstention":abstention,
            "sensitivity_lower_95":sensitivity,"false_positive_or_unknown_upper_95":fpr,
            "eligible":not reasons,"reasons":reasons,
            "interpretation":"Wilson bounds assume independent labelled cases; calibration is class/version specific, not proof of reviewer identity"}

def route_model(registry, request):
    fields(registry,("schema","currency","models"),"model registry")
    require(type(registry["schema"]) is int and registry["schema"]==1,"unsupported registry")
    nonempty(registry["currency"],"currency")
    fields(request,("task_class","capabilities","min_trials","min_acceptance_lower","max_critical_misses",
                    "max_cost_per_accepted_micros","currency","max_reserved_cost_micros","max_reserved_tokens"),"routing request")
    require(request["currency"]==registry["currency"],"currency mismatch")
    nonempty(request["task_class"],"task class")
    wanted=strings(request["capabilities"],"capabilities")
    integer(request["min_trials"],"min trials",1);probability(request["min_acceptance_lower"],"min acceptance")
    for k in ("max_critical_misses","max_cost_per_accepted_micros","max_reserved_cost_micros","max_reserved_tokens"):
        integer(request[k],k)
    require(isinstance(registry["models"],list),"models must be array")
    eligible=[];rejected=[];keys=set()
    for m in registry["models"]:
        fields(m,("model","version","task_class","capabilities","set_kind","evidence_sha256","trials","accepted",
                  "critical_misses","total_charge_micros","reserved_cost_micros","reserved_tokens","limits_enforced"),"model observation")
        for k in ("model","version","task_class"):nonempty(m[k],k)
        hash_value(m["evidence_sha256"],"model evidence")
        key=(m["model"],m["version"],m["task_class"])
        require(key not in keys,"duplicate model/class/version");keys.add(key)
        caps=strings(m["capabilities"],"model capabilities")
        require(m["set_kind"] in {"development","holdout"} and type(m["limits_enforced"]) is bool,"invalid evidence/limits")
        integer(m["trials"],"trials")
        for k in ("accepted","critical_misses"):
            integer(m[k],k);require(m[k]<=m["trials"],"count exceeds trials")
        for k in ("reserved_cost_micros","reserved_tokens"):integer(m[k],k)
        if m["total_charge_micros"] is not None:integer(m["total_charge_micros"],"total cost")
        if m["task_class"]!=request["task_class"]:continue
        lower=lower_wilson(m["accepted"],m["trials"])
        cost=fraction(m["total_charge_micros"],m["accepted"]) if m["total_charge_micros"] is not None else None
        reasons=[]
        if m["set_kind"]!="holdout" or m["trials"]<request["min_trials"]:reasons.append("insufficient holdout")
        if not wanted<=caps:reasons.append("missing capability")
        if lower is None or lower<request["min_acceptance_lower"]:reasons.append("acceptance lower bound")
        if m["critical_misses"]>request["max_critical_misses"]:reasons.append("critical misses")
        if cost is None or cost>request["max_cost_per_accepted_micros"]:reasons.append("unknown/excessive accepted cost")
        if not m["limits_enforced"] or m["reserved_cost_micros"]>request["max_reserved_cost_micros"] or m["reserved_tokens"]>request["max_reserved_tokens"]:
            reasons.append("unbounded/excessive reservation")
        row={"model":m["model"],"version":m["version"],"trials":m["trials"],"lower_95":lower,
             "cost_per_accepted_micros":cost,"reservation":{"cost_micros":m["reserved_cost_micros"],"tokens":m["reserved_tokens"]},
             "evidence_sha256":m["evidence_sha256"]}
        if reasons:rejected.append(row|{"reasons":reasons})
        else:eligible.append(row)
    eligible.sort(key=lambda r:(r["cost_per_accepted_micros"],-r["lower_95"],r["model"],r["version"]))
    return {"task_class":request["task_class"],"selected":eligible[0] if eligible else None,
            "eligible":eligible,"rejected":rejected,
            "note":"no unmeasured fallback; coordinator pins chosen adapter/version before dispatch; observed cost is not a guaranteed provider cap"}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    sp=p.add_subparsers(dest="action",required=True)
    a=sp.add_parser("calibrate")
    for k in ("cases","reviews","policy"):a.add_argument("--"+k,type=Path,required=True);a.add_argument("--"+k+"-sha256",required=True)
    a=sp.add_parser("route")
    for k in ("registry","request"):a.add_argument("--"+k,type=Path,required=True);a.add_argument("--"+k+"-sha256",required=True)
    a=p.parse_args()
    try:
        if a.action=="calibrate":
            c=read_pinned(a.cases,a.cases_sha256);r=read_pinned(a.reviews,a.reviews_sha256);q=read_pinned(a.policy,a.policy_sha256)
            require(r["cases_sha256"]==a.cases_sha256,"wrong calibration set digest")
            result=calibrate(c,r,q)
        else:
            result=route_model(read_pinned(a.registry,a.registry_sha256),read_pinned(a.request,a.request_sha256))
    except (OSError,ValueError,TypeError,KeyError,RuntimeError) as e:
        print(json.dumps({"error":str(e)},ensure_ascii=False));return 2
    print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
    return 0 if (result["eligible"] if a.action=="calibrate" else result["selected"] is not None) else 1
if __name__=="__main__":sys.exit(main())
