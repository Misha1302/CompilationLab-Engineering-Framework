"""Experimental trusted coordinator: persistent bounded DAG, role packets, outcome gates.

This executable is NOT a sandbox. Run it outside the author ACL. Commands must
be trusted adapters (or sandbox launchers), never candidate-supplied commands.
"""
import argparse
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
from context_engine import (ROLES, BLIND, CATEGORIES, fields, require, ident, integer,
    nonempty, hash_value, safe, read_pinned, filehash, write, build)
from library import strings
from quality_gate import evaluate
from quality_step import PREREQUISITES

PHASES=("brief","semantics","concept","implement","verify","accept","release","validate")
REVIEW_ROLES={"cold-reader","verifier","evaluator","release-auditor"}
AUTHOR_ROLES={"researcher","strategist","designer","author","editor"}
# These phases require the existing gate before dispatch; even a manifest cannot waive it.
GATES=PREREQUISITES|{"validate":"G5"}
METRICS=("cost_micros","tokens","wall_seconds")

def caps(value, label, *, total=False):
    fields(value,METRICS,label)
    for k in METRICS:integer(value[k],label+" "+k,1 if k=="wall_seconds" else 0)
    return value

def clean_path(value):
    # Validate canonical relative spelling without following user-controlled paths.
    from pathlib import PurePosixPath
    nonempty(value,"relative path")
    p=PurePosixPath(value)
    require(not p.is_absolute() and p.as_posix()==value and ".." not in p.parts
            and value!="." and "\\" not in value,"invalid relative path")
    return value

def validate(manifest):
    fields(manifest,("schema","work_id","level","currency","budget","gate","adapters","steps"),"runtime manifest")
    require(type(manifest["schema"]) is int and manifest["schema"]==1,"unsupported runtime schema")
    ident(manifest["work_id"],"work id")
    require(manifest["level"] in {"L0","L1","L2","L3"},"invalid level")
    nonempty(manifest["currency"],"currency")
    caps(manifest["budget"],"budget")
    strict=manifest["level"] in {"L2","L3"}
    if strict or manifest["gate"] is not None:
        g=fields(manifest["gate"],("plan","plan_sha256","report"),"gate")
        clean_path(g["plan"]);clean_path(g["report"]);hash_value(g["plan_sha256"],"gate plan")
    adapters=manifest["adapters"]
    require(isinstance(adapters,dict) and adapters,"no trusted adapters")
    for key,a in adapters.items():
        ident(key,"adapter")
        fields(a,("argv","executable_sha256","environment","roles","kind","limits_enforced","dependencies"),"adapter")
        require(isinstance(a["argv"],list) and a["argv"] and all(isinstance(s,str) and s for s in a["argv"]),"invalid argv")
        require(Path(a["argv"][0]).is_absolute(),"adapter executable must be an absolute path")
        hash_value(a["executable_sha256"],"adapter executable")
        require(isinstance(a["dependencies"],dict),"adapter dependencies must be a hash map")
        for path,h in a["dependencies"].items():
            require(Path(path).is_absolute(),"adapter dependency path must be absolute")
            hash_value(h,"adapter dependency")
        env=strings(a["environment"],"adapter environment")
        # No implicit inheritance; explicit env only. These names are still subject to external policy.
        require(not env & {"CL_INPUT_DIR","CL_OUTPUT_DIR","CL_STEP_ID","CL_MAX_TOKENS","CL_MAX_COST_MICROS","CL_TIMEOUT_SECONDS"},
                "reserved environment name")
        require(bool(strings(a["roles"],"adapter roles")) and set(a["roles"])<=ROLES,"invalid adapter roles")
        require(a["kind"] in {"local","model","external"} and type(a["limits_enforced"]) is bool,"invalid adapter kind")
        if a["kind"]!="local":require(a["limits_enforced"],"nonlocal adapter requires externally enforced limits")
    steps=manifest["steps"]
    require(isinstance(steps,list) and steps,"no steps")
    by={}; author_ids=set();review_ids=set();author_sessions=set();review_sessions=set();cold=set();evaluators=set()
    for s in steps:
        keys=("id","phase","role","principal","session","adapter","depends","inputs","outputs",
              "context_bytes","max_output_bytes","max_attempts","reserve","retryable")
        require(isinstance(s,dict) and set(s) in (set(keys),set(keys)|{"knowledge"}),"step: unexpected fields")
        if "knowledge" in s:
            k=fields(s["knowledge"],("directory","manifest_sha256","max_bytes"),"knowledge snapshot")
            clean_path(k["directory"]);hash_value(k["manifest_sha256"],"knowledge manifest")
            integer(k["max_bytes"],"knowledge budget",1)
            require(s["role"]!="cold-reader","blind reader cannot receive knowledge")
        key=ident(s["id"],"step")
        require(key not in by,"duplicate step")
        require(s["phase"] in PHASES and s["role"] in ROLES,"invalid phase/role")
        if s["phase"]=="release":require(s["role"]=="release-auditor" and manifest["gate"] is not None,"release needs explicit gate/auditor")
        require(s["adapter"] in adapters and s["role"] in adapters[s["adapter"]]["roles"],"adapter not authorized for role")
        for k in ("principal","session"):nonempty(s[k],k)
        if s["role"]=="cold-reader":cold.add((s["principal"],s["session"]))
        if s["role"]=="evaluator":evaluators.add((s["principal"],s["session"]))
        if s["role"] in REVIEW_ROLES:
            review_ids.add(s["principal"]);review_sessions.add(s["session"])
        if s["role"] in AUTHOR_ROLES:
            author_ids.add(s["principal"]);author_sessions.add(s["session"])
        strings(s["depends"],"depends")
        require(key not in s["depends"],"self dependency")
        require(isinstance(s["inputs"],list),"inputs must be array")
        ids=set()
        for i in s["inputs"]:
            fields(i,("id","category","source","path","sha256","required"),"input")
            ident(i["id"],"input")
            require(i["id"] not in ids,"duplicate input id");ids.add(i["id"])
            require(i["category"] in CATEGORIES and type(i["required"]) is bool,"invalid input category/required")
            if s["role"]=="cold-reader":require(i["category"] in BLIND,"blind reader input leaks context")
            clean_path(i["path"])
            if i["source"]=="initial":hash_value(i["sha256"],"initial input")
            else:
                require(i["source"] in s["depends"],"input producer must be a direct dependency")
                require(i["sha256"] is None,"generated inputs use recorded output digest")
        outputs=strings(s["outputs"],"outputs")
        require(outputs,"outputs required")
        for p in outputs:clean_path(p)
        for k in ("context_bytes","max_output_bytes","max_attempts"):integer(s[k],k,1)
        caps(s["reserve"],"reservation")
        require(type(s["retryable"]) is bool,"retryable must be boolean")
        if adapters[s["adapter"]]["kind"]=="local":
            require(s["reserve"]["cost_micros"]==0 and s["reserve"]["tokens"]==0,"local adapter cannot reserve model spend")
        if adapters[s["adapter"]]["kind"]=="model":
            require(s["reserve"]["tokens"]>0,"model needs token reservation")
        if adapters[s["adapter"]]["kind"]=="external":
            require(s["phase"]=="release","external-effect adapter requires release phase")
        if s["phase"]=="release" or adapters[s["adapter"]]["kind"]=="external":
            require(not s["retryable"] and s["max_attempts"]==1,"external effects cannot retry automatically")
        by[key]=s
    require(not author_ids & review_ids and not author_sessions & review_sessions,"reviewer overlaps author identity/session")
    require(not any(a==b or x==y for a,x in cold for b,y in evaluators),"cold reader and evaluator must be separate")
    if strict:
        require(any(s["role"]=="author" for s in steps),"L2/L3 needs an author")
        require(any(s["role"]=="cold-reader" and s["phase"]=="verify" for s in steps),"L2/L3 needs independent cold-reader")
    # Dependencies may not move backwards through phase order.
    seen=set();active=set()
    def visit(k):
        require(k not in active,"cyclic steps")
        if k in seen:return
        active.add(k)
        for d in by[k]["depends"]:
            require(d in by,"unknown dependency")
            require(PHASES.index(by[d]["phase"])<=PHASES.index(by[k]["phase"]),"phase dependency goes backward")
            visit(d)
        active.remove(k);seen.add(k)
    for k in by:visit(k)
    return by

def connect(path):
    db=sqlite3.connect(path,timeout=10)
    db.row_factory=sqlite3.Row
    db.executescript("""
      PRAGMA journal_mode=WAL;
      CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS attempts(step TEXT NOT NULL, number INTEGER NOT NULL,
         state TEXT NOT NULL, started REAL NOT NULL, finished REAL,
         reserve TEXT NOT NULL, detail TEXT, outputs TEXT,
         PRIMARY KEY(step,number));
      CREATE UNIQUE INDEX IF NOT EXISTS one_active ON attempts((1)) WHERE state='RUNNING';
      CREATE TABLE IF NOT EXISTS usage(step TEXT NOT NULL, number INTEGER NOT NULL,
         tokens INTEGER NOT NULL, cost_micros INTEGER NOT NULL, receipt_sha256 TEXT NOT NULL,
         PRIMARY KEY(step,number), FOREIGN KEY(step,number) REFERENCES attempts(step,number));
      CREATE TABLE IF NOT EXISTS journal(seq INTEGER PRIMARY KEY AUTOINCREMENT, step TEXT, kind TEXT,
         detail TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP);
    """)
    return db

def event(db,step,kind,detail):
    db.execute("INSERT INTO journal(step,kind,detail) VALUES(?,?,?)",
               (step,kind,json.dumps(detail,ensure_ascii=False)))

def initialize(db, manifest, pin, root, control):
    validate(manifest)
    root=root.resolve();control=control.resolve()
    require(root.is_dir() and control.is_dir(),"workspace/control directory missing")
    for a in manifest["adapters"].values():
        for path in [a["argv"][0],*a["dependencies"]]:
            require(not Path(path).resolve().is_relative_to(root),"adapter executable/dependency must not be author-controlled")
    require(not root.is_relative_to(control) and not control.is_relative_to(root),"control and workspace must be disjoint")
    # Trusted DB path/manifest storage and runner permissions are an external boundary.
    with db:
        db.execute("BEGIN IMMEDIATE")
        expected={"manifest":pin,"work_id":manifest["work_id"],"root":str(root),"control":str(control)}
        actual={r["key"]:r["value"] for r in db.execute("SELECT * FROM meta")}
        if actual:require(actual==expected,"runtime state belongs to another pinned manifest/workspace")
        else:
            db.executemany("INSERT INTO meta(key,value) VALUES(?,?)",expected.items())
            event(db,None,"INITIALIZED",{"manifest":pin,"work_id":manifest["work_id"]})

def latest(db):
    result={}
    for r in db.execute("SELECT * FROM attempts ORDER BY step,number"):
        result[r["step"]]=r
    return result

def consumed(db):
    total={k:0 for k in METRICS}
    for r in db.execute("SELECT reserve FROM attempts"):
        v=json.loads(r["reserve"])
        for k in METRICS:total[k]+=v[k]
    # Conservative reservations are never refunded automatically, even on failure.
    return total

def verify_outputs(db,root):
    for r in db.execute("SELECT * FROM attempts WHERE state='SUCCEEDED'"):
        outputs=json.loads(r["outputs"])
        prefix="outputs/"+r["step"]+"/"
        directory=safe(root,"outputs/"+r["step"])
        require(directory.is_dir(),"frozen output bundle missing")
        actual=set()
        for p in directory.rglob("*"):
            require(not p.is_symlink(),"frozen output symlink")
            if p.is_dir():continue
            require(p.is_file(),"frozen output not regular file")
            actual.add(prefix+p.relative_to(directory).as_posix())
        require(actual==set(outputs),"frozen output membership changed: "+r["step"])
        for rel,h in outputs.items():
            require(filehash(safe(root,rel,exists=True))==h,f"frozen output changed: {rel}")

def usage_summary(db):
    n=db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0]
    rows=list(db.execute("SELECT * FROM usage"))
    times=list(db.execute("SELECT started,finished FROM attempts"))
    return {"recorded_attempts":len(rows),"attempts":n,
            "tokens":sum(r["tokens"] for r in rows) if len(rows)==n else None,
            "cost_micros":sum(r["cost_micros"] for r in rows) if len(rows)==n else None,
            "observed_seconds":sum(max(0,r["finished"]-r["started"]) for r in times)
                if all(r["finished"] is not None for r in times) else None}

def record_usage(db,manifest,receipt,receipt_hash):
    fields(receipt,("schema","work_id","step","attempt","tokens","cost_micros","currency","source"),"usage receipt")
    require(type(receipt["schema"]) is int and receipt["schema"]==1 and receipt["work_id"]==manifest["work_id"]
            and receipt["currency"]==manifest["currency"],"usage identity/currency mismatch")
    nonempty(receipt["source"],"independent billing source");hash_value(receipt_hash,"usage")
    integer(receipt["attempt"],"attempt",1)
    for k in ("tokens","cost_micros"):integer(receipt[k],k)
    with db:
        db.execute("BEGIN IMMEDIATE")
        row=db.execute("SELECT * FROM attempts WHERE step=? AND number=?",(receipt["step"],receipt["attempt"])).fetchone()
        require(row is not None and row["state"]!="RUNNING","usage for nonexistent/in-flight attempt")
        old=db.execute("SELECT * FROM usage WHERE step=? AND number=?",(receipt["step"],receipt["attempt"])).fetchone()
        require(old is None,"usage already recorded")
        db.execute("INSERT INTO usage(step,number,tokens,cost_micros,receipt_sha256) VALUES(?,?,?,?,?)",
                   (receipt["step"],receipt["attempt"],receipt["tokens"],receipt["cost_micros"],receipt_hash))
        cap=json.loads(row["reserve"])
        over=any(receipt[k]>cap[k] for k in ("tokens","cost_micros"))
        event(db,receipt["step"],"BUDGET_OVERRUN" if over else "USAGE_RECORDED",
              {"attempt":receipt["attempt"],"receipt_sha256":receipt_hash})
    return {"recorded":True,"overrun":over,"usage":usage_summary(db)}

def status(db,manifest,root):
    by=validate(manifest);ls=latest(db)
    verify_outputs(db,root)
    return {"work_id":manifest["work_id"],"states":{k:ls[k]["state"] if k in ls else "PENDING" for k in by},
            "reserved":consumed(db),"budget":manifest["budget"],"actual_usage":usage_summary(db),
            "events":db.execute("SELECT COUNT(*) FROM journal").fetchone()[0],
            "budget_overrun":bool(db.execute("SELECT 1 FROM journal WHERE kind='BUDGET_OVERRUN' LIMIT 1").fetchone()),
            "execution_complete":all(k in ls and ls[k]["state"]=="SUCCEEDED" for k in by),
            "note":"SUCCEEDED means execution and output capture, not quality acceptance"}

def choose(db, manifest, root):
    by=validate(manifest);ls=latest(db)
    if db.execute("SELECT 1 FROM journal WHERE kind='BUDGET_OVERRUN' LIMIT 1").fetchone():
        return None,"observed budget overrun; new approved plan required"
    if any(r["state"] in {"RUNNING","UNKNOWN"} for r in ls.values()):
        return None,"unreconciled attempt; operator must inspect it"
    verify_outputs(db,root)
    for s in manifest["steps"]:
        key=s["id"];r=ls.get(key)
        if r and r["state"]=="SUCCEEDED":continue
        if r and (r["state"]!="FAILED" or not s["retryable"] or r["number"]>=s["max_attempts"]):continue
        if any(d not in ls or ls[d]["state"]!="SUCCEEDED" for d in s["depends"]):continue
        # Do not let a later phase run while a prior declared step is unfinished.
        if any(PHASES.index(t["phase"])<PHASES.index(s["phase"]) and
               (t["id"] not in ls or ls[t["id"]]["state"]!="SUCCEEDED") for t in manifest["steps"]):continue
        remaining=consumed(db)
        if any(remaining[k]+s["reserve"][k]>manifest["budget"][k] for k in METRICS):
            continue
        return s,None
    if all(k in ls and ls[k]["state"]=="SUCCEEDED" for k in by):return None,"COMPLETE"
    return None,"blocked by dependency, failed step or budget"

def make_context(root, control, s, ls, dest):
    items=[]
    for i in s["inputs"]:
        path=i["path"]
        if i["source"]=="initial":
            h=i["sha256"]
        else:
            prefix="outputs/"+i["source"]+"/"
            path=prefix+path
            outputs=json.loads(ls[i["source"]]["outputs"])
            require(path in outputs,"requested input not among frozen producer outputs")
            h=outputs[path]
        items.append({"id":i["id"],"category":i["category"],"path":path,"sha256":h,
                      "roles":[s["role"]],"required":i["required"]})
    result=build(root,items,s["role"],s["context_bytes"],dest)
    if "knowledge" in s:
        k=s["knowledge"]
        source=safe(control,k["directory"])
        require(source.is_dir(),"knowledge snapshot missing")
        manifest_path=safe(source,"knowledge.json",exists=True)
        doc=read_pinned(manifest_path,k["manifest_sha256"])
        fields(doc,("schema","role","records","omitted","files"),"knowledge manifest")
        require(type(doc["schema"]) is int and doc["schema"]==1 and doc["role"]==s["role"],"knowledge role mismatch")
        require(isinstance(doc["files"],dict),"knowledge files must be hash map")
        total=manifest_path.stat().st_size
        dest_k=dest/"knowledge";dest_k.mkdir()
        shutil.copyfile(manifest_path,dest_k/"knowledge.json")
        require(filehash(dest_k/"knowledge.json")==k["manifest_sha256"],"knowledge manifest changed")
        for name,h in doc["files"].items():
            hash_value(h,"knowledge file")
            require("/" not in name and name.startswith(h+".") and name!="knowledge.json","invalid knowledge filename")
            src=safe(source,name,exists=True);total+=src.stat().st_size
            require(total<=k["max_bytes"],"knowledge exceeds byte cap")
            require(filehash(src)==h,"knowledge file changed")
            shutil.copyfile(src,dest_k/name)
            require(filehash(dest_k/name)==h,"knowledge copy changed")
        require(total<=k["max_bytes"],"knowledge exceeds byte cap")
        result["knowledge"]={"manifest_sha256":k["manifest_sha256"],"directory":"knowledge","bytes":total}
        write(dest/"context.json",result)
    return result

def check_gate(manifest,s,root,control,approval_path,approval_sha):
    target=GATES.get(s["phase"])
    if target is None:return
    if manifest["level"] in {"L0","L1"} and s["phase"]!="release" and manifest["gate"] is None:return
    g=manifest["gate"]
    require(g is not None and approval_path is not None and approval_sha is not None,
            f"{s['phase']} requires trusted approvals for {target}")
    require(approval_path.resolve().is_relative_to(control.resolve()),"approval file outside trusted control")
    plan=safe(control,g["plan"],exists=True)
    report=safe(root,g["report"],exists=True)
    # Bind the quality plan to the runtime work ID, and author identities to the
    # actual manifest. Identity authenticity itself is the coordinator's job.
    p=read_pinned(plan,g["plan_sha256"])
    require(p["work_id"]==manifest["work_id"],"gate work id mismatch")
    if manifest["level"] in {"L2","L3"}:
        require(p["level"]==manifest["level"],"gate level mismatch")
    authors={(a["principal"],a["session"]) for a in p["authors"]}
    declared={(x["principal"],x["session"]) for x in manifest["steps"] if x["role"] in AUTHOR_ROLES}
    require(declared<=authors,"gate omits declared authors")
    r=evaluate(root,plan,report,approval_path,target,g["plan_sha256"],approval_sha)
    require(r["pass"],"quality gate "+target+" refused: "+"; ".join(r["reasons"]))

def collect(out, s):
    expected=set(s["outputs"]);found={};total=0
    require(out.is_dir() and not out.is_symlink(),"missing output directory")
    for p in sorted(out.rglob("*")):
        require(not p.is_symlink(),"output symlink refused")
        if p.is_dir():continue
        require(p.is_file(),"output not regular file")
        rel=p.relative_to(out).as_posix()
        require(rel in expected,"undeclared output: "+rel)
        size=p.stat().st_size
        require(size>0,"empty output: "+rel)
        total+=size
        require(total<=s["max_output_bytes"],"output byte budget exceeded")
        found[rel]=filehash(p)
    require(set(found)==expected,"missing declared outputs")
    return found

def run_adapter(adapter,s,attempt_dir):
    executable=Path(adapter["argv"][0])
    require(executable.is_file() and filehash(executable)==adapter["executable_sha256"],"adapter executable changed")
    for path,h in adapter["dependencies"].items():
        require(Path(path).is_file() and filehash(Path(path))==h,"adapter dependency changed: "+path)
    # Commands and argv are pinned in trusted manifest. A production adapter must
    # enforce filesystem/network quotas and access isolation externally.
    env={k:os.environ[k] for k in adapter["environment"] if k in os.environ}
    env.update(CL_INPUT_DIR=str(attempt_dir/"input"),CL_OUTPUT_DIR=str(attempt_dir/"output"),
               CL_STEP_ID=s["id"],CL_MAX_TOKENS=str(s["reserve"]["tokens"]),
               CL_MAX_COST_MICROS=str(s["reserve"]["cost_micros"]),CL_TIMEOUT_SECONDS=str(s["reserve"]["wall_seconds"]))
    # Suppress unbounded stdout/stderr. Adapter writes declared artifacts; real
    # logs/usage must be collected by its trusted supervisor with quotas.
    with subprocess.Popen(adapter["argv"],cwd=attempt_dir,env=env,stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                          start_new_session=(os.name=="posix")) as process:
        try:return process.wait(timeout=s["reserve"]["wall_seconds"])
        except subprocess.TimeoutExpired:
            if os.name=="posix":
                try:os.killpg(process.pid,signal.SIGKILL)
                except ProcessLookupError:pass
            else:process.kill()
            process.wait()
            raise ValueError("adapter timeout; reserved budget retained")

def step(db,manifest,root,control,approval_path=None,approval_sha=None):
    root=root.resolve();control=control.resolve()
    with db:
        db.execute("BEGIN IMMEDIATE")
        s,reason=choose(db,manifest,root)
        if not s:return {"executed":False,"reason":reason}
        # Fail before reservation or subprocess when authorization is unavailable.
        try:
            check_gate(manifest,s,root,control,approval_path,approval_sha)
        except (OSError,ValueError,TypeError,KeyError) as e:
            return {"executed":False,"step":s["id"],"reason":str(e)}
        ls=latest(db);r=ls.get(s["id"]);number=(r["number"]+1 if r else 1)
        adapter=manifest["adapters"][s["adapter"]]
        db.execute("INSERT INTO attempts(step,number,state,started,reserve) VALUES(?,?,?,?,?)",
                   (s["id"],number,"RUNNING",time.time(),json.dumps(s["reserve"])))
        event(db,s["id"],"RESERVED",{"attempt":number,"reservation":s["reserve"],"adapter":s["adapter"]})
    # RUNNING is durable before invoking any external process; a crash does not
    # cause a second invocation. Every attempt gets a separate fresh directory.
    attempt_dir=control/"runs"/s["id"]/str(number)
    state="FAILED";detail="";outputs=None
    try:
        require(not attempt_dir.exists(),"attempt directory already exists")
        attempt_dir.mkdir(parents=True)
        make_context(root,control,s,ls,attempt_dir/"input")
        out=attempt_dir/"output";out.mkdir()
        # A nonretryable external action may have succeeded even if its output
        # is missing or the process crashes; mark UNKNOWN on uncertainty.
        rc=run_adapter(adapter,s,attempt_dir)
        require(rc==0,"adapter exit "+str(rc))
        found=collect(out,s)
        final=safe(root,"outputs/"+s["id"])
        require(not final.exists(),"refusing to overwrite frozen outputs")
        final.parent.mkdir(parents=True,exist_ok=True)
        # Copy to a temporary directory on destination filesystem, verify again
        # and atomically rename. If interrupted after rename, recovery stops.
        with tempfile.TemporaryDirectory(dir=final.parent,prefix=".capture-") as tmp:
            capture=Path(tmp)/"artifact";shutil.copytree(out,capture)
            require(collect(capture,s)==found,"output changed during capture")
            capture.rename(final)
        outputs={"outputs/"+s["id"]+"/"+p:h for p,h in found.items()}
        state="SUCCEEDED";detail="adapter executed and declared outputs captured"
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,subprocess.SubprocessError) as e:
        detail=str(e)
        if adapter["kind"]=="external" or s["phase"]=="release" or (root/"outputs"/s["id"]).exists():state="UNKNOWN"
    with db:
        db.execute("BEGIN IMMEDIATE")
        cur=db.execute("UPDATE attempts SET state=?,finished=?,detail=?,outputs=? WHERE step=? AND number=? AND state='RUNNING'",
                       (state,time.time(),detail,json.dumps(outputs) if outputs else None,s["id"],number))
        require(cur.rowcount==1,"attempt state changed while running")
        event(db,s["id"],state,{"attempt":number,"detail":detail,"outputs":outputs})
    return {"executed":True,"step":s["id"],"attempt":number,"state":state,"detail":detail,"outputs":outputs}

def recover(db, step_id, operator, reason):
    # Operator must first stop/inspect any actual process. Never bless unknown
    # external side effects or automatically retry an interrupted attempt.
    nonempty(operator,"operator");nonempty(reason,"reason")
    with db:
        db.execute("BEGIN IMMEDIATE")
        r=latest(db).get(step_id)
        require(r is not None and r["state"] in {"RUNNING","UNKNOWN"},"no interrupted attempt")
        db.execute("UPDATE attempts SET state='UNKNOWN',finished=?,detail=? WHERE step=? AND number=?",
                   (time.time(),reason,step_id,r["number"]))
        event(db,step_id,"RECONCILIATION_REQUIRED",{"operator":operator,"reason":reason})
    return {"state":"UNKNOWN","note":"inspect actual effects; resume only via a newly approved plan, no automatic retry"}

def reconcile_local(db,manifest,root,step_id,operator,reason,confirmed):
    """Allow a stopped safe local attempt to retry only on explicit no-effects attestation."""
    require(confirmed is True,"explicit no-effects attestation required")
    nonempty(operator,"operator");nonempty(reason,"reason")
    s=validate(manifest).get(step_id)
    require(s is not None and s["retryable"] and s["phase"]!="release"
            and manifest["adapters"][s["adapter"]]["kind"]=="local","only retryable local steps may reconcile")
    require(not safe(root,"outputs/"+step_id).exists(),"frozen output exists; reconcile with new plan")
    with db:
        db.execute("BEGIN IMMEDIATE")
        r=latest(db).get(step_id)
        require(r is not None and r["state"] in {"RUNNING","UNKNOWN"},"no interrupted attempt")
        db.execute("UPDATE attempts SET state='FAILED',finished=?,detail=? WHERE step=? AND number=?",
                   (time.time(),reason,step_id,r["number"]))
        event(db,step_id,"LOCAL_RECONCILED",{"operator":operator,"reason":reason,"attempt":r["number"]})
    return {"state":"FAILED","note":"attempt and reservation retained; retry subject to original limits"}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for k in ("root","control","manifest"):p.add_argument("--"+k,type=Path,required=True)
    p.add_argument("--manifest-sha256",required=True)
    sp=p.add_subparsers(dest="action",required=True)
    sp.add_parser("status")
    sp.add_parser("journal")
    a=sp.add_parser("step");a.add_argument("--approvals",type=Path);a.add_argument("--approvals-sha256")
    a=sp.add_parser("run");a.add_argument("--approvals",type=Path);a.add_argument("--approvals-sha256");a.add_argument("--max-steps",type=int,required=True)
    a=sp.add_parser("recover");a.add_argument("--step",required=True);a.add_argument("--operator",required=True);a.add_argument("--reason",required=True)
    a=sp.add_parser("reconcile-local");a.add_argument("--step",required=True);a.add_argument("--operator",required=True);a.add_argument("--reason",required=True);a.add_argument("--confirm-stopped-no-effects",action="store_true")
    a=sp.add_parser("record-usage");a.add_argument("--receipt",type=Path,required=True);a.add_argument("--receipt-sha256",required=True)
    a=p.parse_args()
    try:
        require(a.manifest.resolve().is_relative_to(a.control.resolve()),"manifest outside trusted control")
        manifest=read_pinned(a.manifest,a.manifest_sha256)
        with closing(connect(a.control/"runtime.sqlite")) as db:
            initialize(db,manifest,a.manifest_sha256,a.root,a.control)
            if a.action=="status":result=status(db,manifest,a.root)
            elif a.action=="journal":
                result={"events":[dict(row)|{"detail":json.loads(row["detail"])} for row in db.execute("SELECT * FROM journal ORDER BY seq")]}
            elif a.action=="recover":result=recover(db,a.step,a.operator,a.reason)
            elif a.action=="reconcile-local":
                result=reconcile_local(db,manifest,a.root,a.step,a.operator,a.reason,a.confirm_stopped_no_effects)
            elif a.action=="record-usage":
                require(a.receipt.resolve().is_relative_to(a.control.resolve()),"usage receipt outside trusted control")
                result=record_usage(db,manifest,read_pinned(a.receipt,a.receipt_sha256),a.receipt_sha256)
            elif a.action=="step":result=step(db,manifest,a.root,a.control,a.approvals,a.approvals_sha256)
            else:
                integer(a.max_steps,"max steps",1);results=[]
                for _ in range(a.max_steps):
                    r=step(db,manifest,a.root,a.control,a.approvals,a.approvals_sha256);results.append(r)
                    if not r["executed"] or r["state"]!="SUCCEEDED":break
                result={"steps":results,"state":status(db,manifest,a.root)}
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,sqlite3.Error) as e:
        print(json.dumps({"error":str(e)},ensure_ascii=False));return 2
    print(json.dumps(result,ensure_ascii=False,indent=2))
    if a.action=="step":return 0 if result.get("state")=="SUCCEEDED" or result.get("reason")=="COMPLETE" else 1
    if a.action=="run":
        return 0 if result["state"]["execution_complete"] and all(r.get("state")=="SUCCEEDED" or r.get("reason")=="COMPLETE" for r in results) else 1
    return 0
if __name__=="__main__":sys.exit(main())
