"""Offline three-arm artifact trial: freeze assignments, blind actual files, score independent observations.

This tool does not invoke models, approve evidence, or prove that a human saw the artifacts.
Use a trusted coordinator, separate author workspaces, and an external model/budget runner.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import random
import re
import shutil
import statistics
import sys
import tempfile
from library import parse_json, strings

ARMS = ("baseline", "current", "experimental")
GENRES = {"presentation", "interface", "research", "text", "engineering"}
ID = re.compile(r"[a-z0-9][a-z0-9-]{0,80}")
HEX = re.compile(r"[0-9a-f]{64}")
METRICS = ("attempts", "milliseconds", "charge_micros", "human_seconds")

def need(ok, message):
    if not ok:
        raise ValueError(message)

def fields(x, keys, label):
    need(isinstance(x, dict) and set(x) == set(keys), label + ": unexpected fields")
    return x

def nonempty(x, label):
    need(isinstance(x, str) and x.strip(), label + ": expected nonempty string")
    return x

def num(x, label, *, nullable=False, minimum=0):
    if x is None and nullable:
        return x
    need(type(x) is int and x >= minimum, label + ": invalid integer")
    return x

def filehash(path):
    return sha256(path.read_bytes()).hexdigest()

def load(path):
    return parse_json(path.read_bytes())

def pin(path, expected):
    need(isinstance(expected, str) and HEX.fullmatch(expected) and filehash(path) == expected, "protected digest mismatch")
    return load(path)

def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)+"\n", encoding="utf-8")

def budget(cases, attempts, max_micros, remaining):
    for k,v in (("cases",cases),("attempts",attempts),("max_micros",max_micros)):
        num(v,k,minimum=1)
    num(remaining,"remaining")
    total = cases * len(ARMS) * attempts * max_micros
    return {"runs": cases*len(ARMS), "max_attempts_total":cases*len(ARMS)*attempts,
            "upper_micros":total, "remaining_micros":remaining, "fits_declared_caps":total <= remaining}

def cases_from(path):
    doc = load(path)
    fields(doc, ("schema","set_kind","cases"), "cases")
    need(type(doc["schema"]) is int and doc["schema"]==1 and doc["set_kind"] in ("development","holdout"), "invalid cases schema")
    need(isinstance(doc["cases"],list) and doc["cases"], "empty cases")
    result={}
    for c in doc["cases"]:
        fields(c, ("id","genre","task","criteria"), "case")
        need(isinstance(c["id"],str) and ID.fullmatch(c["id"]) and c["id"] not in result, "invalid/duplicate case")
        need(c["genre"] in GENRES, "unknown genre")
        nonempty(c["task"],"task")
        need(isinstance(c["criteria"],list) and c["criteria"], "criteria required")
        seen=set()
        for k in c["criteria"]:
            fields(k, ("id","criterion","critical"), "criterion")
            need(isinstance(k["id"],str) and ID.fullmatch(k["id"]) and k["id"] not in seen and type(k["critical"]) is bool, "invalid/duplicate criterion")
            seen.add(k["id"])
            nonempty(k["criterion"],"criterion")
        need(any(k["critical"] for k in c["criteria"]), "no critical criterion")
        result[c["id"]]=c
    return doc["set_kind"],result

def assign(case_path, seed, model, base_version, current_version, experimental_version, currency):
    kind,cases=cases_from(case_path)
    for k,v in (("model",model),("baseline",base_version),("current",current_version),("experimental",experimental_version),("currency",currency)):
        nonempty(v,k)
    # This map must remain private. Randomness is reproducible with a coordinator-held seed.
    rng=random.Random(seed)
    rows=[]
    for cid in cases:
        order=list(ARMS)
        rng.shuffle(order)
        for arm in order:
            rows.append({"blind_id":f"{rng.getrandbits(128):032x}", "case":cid, "arm":arm})
    rng.shuffle(rows)
    return {"schema":1,"case_sha256":filehash(case_path),"set_kind":kind,"model":model,
            "versions":dict(zip(ARMS,(base_version,current_version,experimental_version))),
            "currency":currency,"assignments":rows}

def validate_assignment(plan, cases, case_hash, kind):
    fields(plan, ("schema","case_sha256","set_kind","model","versions","currency","assignments"), "assignment")
    need(type(plan["schema"]) is int and plan["schema"]==1 and plan["case_sha256"]==case_hash and plan["set_kind"]==kind, "assignment/case mismatch")
    fields(plan["versions"], ARMS, "versions")
    for v in [plan["model"],plan["currency"],*plan["versions"].values()]:
        nonempty(v,"trial metadata")
    ids=set(); pairs=set()
    need(isinstance(plan["assignments"],list),"assignments must be array")
    for row in plan["assignments"]:
        fields(row, ("blind_id","case","arm"), "assignment row")
        b=row["blind_id"]; pair=(row["case"],row["arm"])
        need(isinstance(b,str) and re.fullmatch(r"[a-f0-9]{32}",b) and b not in ids, "invalid/duplicate blind ID")
        need(pair[0] in cases and pair[1] in ARMS and pair not in pairs, "invalid/duplicate case-arm")
        ids.add(b);pairs.add(pair)
    need(pairs=={(cid,a) for cid in cases for a in ARMS}, "incomplete assignment")
    return ids

def artifact_tree(root):
    # Snapshot exact bytes; exclude symlinks and special files (including root).
    need(root.is_dir() and not root.is_symlink(), "artifact directory missing or symlink")
    items={}
    total=0
    for p in sorted(root.rglob("*")):
        need(not p.is_symlink(), "artifact symlink refused")
        if p.is_dir():
            continue
        need(p.is_file(), "not a regular artifact")
        rel=p.relative_to(root).as_posix()
        need(not any(part.startswith(".") for part in Path(rel).parts), "hidden metadata is not a review artifact")
        total+=p.stat().st_size
        need(total<=100_000_000 and len(items)<2000, "artifact bundle too large")
        items[rel]=filehash(p)
    need(items,"empty artifact bundle")
    return items

def run_metadata(path):
    m=load(path)
    fields(m, ("status","claimed_ready",*METRICS), "run metrics")
    need(m["status"] in ("COMPLETED","FAILED","BLOCKED","NOT_RUN") and type(m["claimed_ready"]) is bool, "invalid run status")
    for k in METRICS: num(m[k],k,nullable=k!="attempts")
    need(m["status"]!="COMPLETED" or m["attempts"]>=1, "completed without attempt")
    need(m["status"]!="NOT_RUN" or m["attempts"]==0, "NOT_RUN with attempts")
    need(m["status"]=="COMPLETED" or not m["claimed_ready"] or m["attempts"]>=1,"readiness without run")
    return m

def prepare(case_path, plan_path, plan_hash, runs, packet, ledger_path):
    kind,cases=cases_from(case_path)
    plan=pin(plan_path,plan_hash)
    ids=validate_assignment(plan,cases,filehash(case_path),kind)
    need(not packet.exists() and not ledger_path.exists(),"refusing to overwrite review packet/ledger")
    need(not ledger_path.resolve().is_relative_to(packet.resolve()),"private ledger must be outside reviewer packet")
    need(runs.is_dir() and {p.name for p in runs.iterdir()}==ids, "one recorded run directory per blind ID required")
    # Keep metrics, arm, author/session and logs out of the reviewer packet.
    packet.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=packet.parent,prefix=".blind-") as tmp:
        out=Path(tmp)/"packet";out.mkdir()
        entries=[]; run_hashes={}
        for row in plan["assignments"]:
            b=row["blind_id"];source=runs/b
            need(source.is_dir() and not source.is_symlink(),"invalid run directory")
            metrics_path=source/"metrics.json"
            need(metrics_path.is_file() and not metrics_path.is_symlink(),"invalid metrics file")
            h=filehash(metrics_path); m=run_metadata(metrics_path)
            need(filehash(metrics_path)==h,"metrics changed during snapshot")
            run_hashes[b]=h
            entry={"blind_id":b,"case":row["case"],"artifacts":{}}
            dest=out/b;dest.mkdir()
            for phase in ("first","final"):
                src=source/phase
                if src.exists():
                    snap=artifact_tree(src)
                    shutil.copytree(src,dest/phase)
                    need(artifact_tree(dest/phase)==snap,"artifact changed during snapshot")
                    entry["artifacts"][phase]=snap
                elif m["status"]=="COMPLETED":
                    raise ValueError("completed run missing "+phase)
            entries.append(entry)
        write(out/"rubrics.json", {"schema":1,"set_kind":kind,"cases":list(cases.values()),"entries":entries})
        # The coordinator must inspect artifacts for incidental arm labels before reviewer access.
        out.rename(packet)
    packet_hash=filehash(packet/"rubrics.json")
    write(ledger_path,{"schema":1,"plan_sha256":plan_hash,"packet_sha256":packet_hash,"metrics":run_hashes})
    return {"packet_sha256":packet_hash,"ledger_sha256":filehash(ledger_path),"entries":len(entries)}

def validate_review(c, observed, snapshot):
    fields(observed, ("artifact_hashes","criteria"),"review phase")
    need(observed["artifact_hashes"]==snapshot,"review is for another artifact")
    expected={k["id"]:k for k in c["criteria"]}
    results=observed["criteria"]
    need(isinstance(results,dict) and set(results)==set(expected),"missing/unknown criterion")
    critical=0; unknown=0; failures=0
    for key,value in results.items():
        fields(value,("verdict","observation"),"criterion review")
        need(value["verdict"] in ("PASS","FAIL","UNKNOWN"),"invalid verdict")
        nonempty(value["observation"],"observed evidence/limitation")
        failures+=value["verdict"]=="FAIL"
        unknown+=value["verdict"]=="UNKNOWN"
        critical+=expected[key]["critical"] and value["verdict"]!="PASS"
    return {"accepted":critical==0 and unknown==0 and failures==0,
            "critical_unmet":critical,"failed_criteria":failures,"unknown_criteria":unknown}

def score(case_path, plan_path, plan_hash, runs, packet, packet_hash, ledger_path, ledger_hash, review_path, review_hash):
    kind,cases=cases_from(case_path)
    plan=pin(plan_path,plan_hash)
    ids=validate_assignment(plan,cases,filehash(case_path),kind)
    ledger=pin(ledger_path,ledger_hash)
    fields(ledger,("schema","plan_sha256","packet_sha256","metrics"),"private run ledger")
    need(type(ledger["schema"]) is int and ledger["schema"]==1 and ledger["plan_sha256"]==plan_hash and ledger["packet_sha256"]==packet_hash,"run ledger identity mismatch")
    need(isinstance(ledger["metrics"],dict) and set(ledger["metrics"])==ids,"run ledger incomplete")
    need(runs.is_dir() and {p.name for p in runs.iterdir()}==ids,"run set changed")
    rubric=pin(packet/"rubrics.json",packet_hash)
    need(rubric["schema"]==1 and rubric["set_kind"]==kind and rubric["cases"]==list(cases.values()),"rubric mismatch")
    entries={}
    for e in rubric["entries"]:
        fields(e,("blind_id","case","artifacts"),"packet entry")
        b=e["blind_id"];need(b in ids and b not in entries,"invalid packet ID")
        need(isinstance(e["artifacts"],dict) and set(e["artifacts"])<={"first","final"},"invalid artifact phases")
        for phase,snap in e["artifacts"].items():
            need(artifact_tree(packet/b/phase)==snap,"packet artifact changed")
            need(artifact_tree(runs/b/phase)==snap,"original artifact changed")
        entries[b]=e
    need(set(entries)==ids,"packet incomplete")
    review=pin(review_path,review_hash)
    fields(review,("schema","packet_sha256","reviewer","blind","results"),"review")
    need(type(review["schema"]) is int and review["schema"]==1 and review["packet_sha256"]==packet_hash and review["blind"] is True,"review is not pinned/blind")
    nonempty(review["reviewer"],"reviewer")
    need(isinstance(review["results"],dict) and set(review["results"])==ids,"one review entry per assignment required")
    per={}
    for row in plan["assignments"]:
        b=row["blind_id"]; e=entries[b]
        need(row["case"]==e["case"],"case changed")
        observed=review["results"][b]
        need(isinstance(observed,dict) and set(observed)==set(e["artifacts"]),"missing/unknown review phase")
        mpath=runs/b/"metrics.json"
        need(mpath.is_file() and not mpath.is_symlink() and filehash(mpath)==ledger["metrics"][b],"run metrics changed")
        m=run_metadata(mpath)
        need(filehash(mpath)==ledger["metrics"][b],"run metrics changed during read")
        need({phase for phase in ("first","final") if (runs/b/phase).exists()}==set(e["artifacts"]),"run phases changed")
        need(m["status"]!="COMPLETED" or set(observed)=={"first","final"},"completed run missing phase")
        phases={phase:validate_review(cases[row["case"]],v,e["artifacts"][phase]) for phase,v in observed.items()}
        final_ok=m["status"]=="COMPLETED" and phases.get("final",{}).get("accepted",False)
        first_ok=bool(phases.get("first",{}).get("accepted",False))
        per[(row["case"],row["arm"])]=m | {"first_accepted":first_ok,"accepted":final_ok,
          "false_ready":m["claimed_ready"] and not final_ok,"final_review":phases.get("final")}
    summary={}
    for arm in ARMS:
        vals=[v for (_,a),v in per.items() if a==arm]
        n=len(vals); accepted=sum(v["accepted"] for v in vals)
        totals={k:sum(v[k] for v in vals) if all(v[k] is not None for v in vals) else None for k in METRICS}
        summary[arm]={"assigned":n,"completed":sum(v["status"]=="COMPLETED" for v in vals),"accepted":accepted,
            "first_accepted":sum(v["first_accepted"] for v in vals),"false_ready":sum(v["false_ready"] for v in vals),
            "final_reviewed":sum(v["final_review"] is not None for v in vals),
            "critical_unmet_reviewed":sum(v["final_review"]["critical_unmet"] for v in vals if v["final_review"] is not None),
            "totals":totals,"known_metric_counts":{k:sum(v[k] is not None for v in vals) for k in METRICS},
            "cost_per_accepted_micros":totals["charge_micros"]/accepted if accepted and totals["charge_micros"] is not None else None}
    comparisons={}
    for control in ("baseline","current"):
        rows=[(per[(cid,"experimental")],per[(cid,control)]) for cid in cases]
        comparisons[control]={"pairs":len(rows),
            "accepted_wins":sum(a["accepted"] and not b["accepted"] for a,b in rows),
            "accepted_losses":sum(b["accepted"] and not a["accepted"] for a,b in rows),
            "median_paired_differences":{k:statistics.median(d) if (d:=[a[k]-b[k] for a,b in rows if a[k] is not None and b[k] is not None]) else None for k in METRICS},
            "complete_pairs":{k:sum(a[k] is not None and b[k] is not None for a,b in rows) for k in METRICS}}
    return {"set_kind":kind,"model":plan["model"],"versions":plan["versions"],"currency":plan["currency"],"arms":summary,
            "experimental_vs":comparisons,"interpretation":"descriptive only; review provenance and budget enforced externally; no population inference"}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    sp=p.add_subparsers(dest="action",required=True)
    b=sp.add_parser("budget")
    for k in ("cases","attempts","max-micros","remaining"):b.add_argument("--"+k,type=int,required=True)
    a=sp.add_parser("assign")
    a.add_argument("--cases",type=Path,required=True);a.add_argument("--output",type=Path,required=True)
    a.add_argument("--seed",type=int,required=True)
    for k in ("model","baseline","current","experimental","currency"):a.add_argument("--"+k,required=True)
    for name in ("prepare","score"):
        q=sp.add_parser(name)
        for k in ("cases","plan","runs","packet","ledger"):q.add_argument("--"+k,type=Path,required=True)
        q.add_argument("--plan-sha256",required=True)
        if name=="score":
            q.add_argument("--packet-sha256",required=True);q.add_argument("--ledger-sha256",required=True);q.add_argument("--review",type=Path,required=True);q.add_argument("--review-sha256",required=True)
    a=p.parse_args()
    try:
        if a.action=="budget":
            result=budget(a.cases,a.attempts,a.max_micros,a.remaining)
        elif a.action=="assign":
            need(not a.output.exists(),"refusing to overwrite assignment")
            write(a.output,assign(a.cases,a.seed,a.model,a.baseline,a.current,a.experimental,a.currency))
            result={"plan_sha256":filehash(a.output),"private_assignment":True}
        elif a.action=="prepare":
            result=prepare(a.cases,a.plan,a.plan_sha256,a.runs,a.packet,a.ledger)
        else:
            result=score(a.cases,a.plan,a.plan_sha256,a.runs,a.packet,a.packet_sha256,a.ledger,a.ledger_sha256,a.review,a.review_sha256)
    except (OSError,ValueError,TypeError,KeyError,RuntimeError) as e:
        print(json.dumps({"error":str(e)},ensure_ascii=False));return 2
    print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
    return 1 if a.action=="budget" and not result["fits_declared_caps"] else 0
if __name__=="__main__":
    sys.exit(main())
