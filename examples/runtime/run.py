"""Run an actual two-process local workflow with persisted state and frozen reference.

The demonstration uses synthetic approved knowledge and deterministic code only.
No paid model calls, external actions, or claimed independent user validation.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"scripts"))
from context_engine import filehash,write
from knowledge_store import connect,propose,approve,export

def demo(base):
    work=base/"work";control=base/"control";refs=base/"references"
    for p in (work,control,refs):p.mkdir()
    ref=refs/"reference.txt";ref.write_text("Show the computation before the result.\n")
    record={"id":"example","scope":"project","domain":"education","project":"demo","task":None,"genre":"lesson",
            "kind":"preference","polarity":"positive","topic":"example","text":"Show computation before result",
            "origin":"OWNER","source":"synthetic owner fixture","evidence":{"reference.txt":filehash(ref)},
            "valid_until":None,"supersedes":None,"roles":["author"]}
    db=connect(control/"knowledge.sqlite")
    try:
        propose(db,record,"fixture-proposer",refs)
        approve(db,"example","fixture-owner",refs,owner=True)
        snapshot=export(db,refs,control/"snapshot",project="demo",domain="education",task="sum",
                        genre="lesson",topics=["example"],role="author",max_bytes=8192)
    finally:db.close()
    write(work/"task.json",{"a":2,"b":3})
    task_input={"id":"task","category":"task","source":"initial","path":"task.json",
                "sha256":filehash(work/"task.json"),"required":True}
    def job(key,role,phase,depends,inputs,output):
        return {"id":key,"role":role,"phase":phase,"principal":"fixture-"+role,"session":"fixture-"+role,
                "adapter":"local","depends":depends,"inputs":inputs,"outputs":[output],"context_bytes":8192,
                "max_output_bytes":8192,"max_attempts":1,"reserve":{"tokens":0,"cost_micros":0,"wall_seconds":5},
                "retryable":False}
    first=job("write","author","brief",[],[task_input],"answer.txt")
    first["knowledge"]={"directory":"snapshot","manifest_sha256":snapshot["manifest_sha256"],"max_bytes":8192}
    second=job("verify","verifier","verify",["write"],[task_input,{"id":"artifact","category":"artifact",
                "source":"write","path":"answer.txt","sha256":None,"required":True}],"observation.json")
    adapter=Path(__file__).with_name("adapter.py").resolve()
    exe=Path(sys.executable).absolute()
    plan={"schema":1,"work_id":"demo","level":"L1","currency":"RUB",
          "budget":{"tokens":0,"cost_micros":0,"wall_seconds":10},"gate":None,
          "adapters":{"local":{"argv":[str(exe),str(adapter)],"executable_sha256":filehash(exe),
                     "dependencies":{str(adapter):filehash(adapter)},"environment":[],"roles":["author","verifier"],
                     "kind":"local","limits_enforced":False}},"steps":[first,second]}
    path=control/"manifest.json";write(path,plan)
    cmd=[sys.executable,str(ROOT/"scripts/runtime.py"),"--root",str(work),"--control",str(control),
         "--manifest",str(path),"--manifest-sha256",filehash(path)]
    def invoke(*args):
        p=subprocess.run(cmd+list(args),capture_output=True,text=True,check=True)
        return json.loads(p.stdout)
    a=invoke("step");assert a["state"]=="SUCCEEDED"
    # Separate CLI process reopens SQLite and resumes exactly the next job.
    b=invoke("step");assert b["state"]=="SUCCEEDED"
    st=invoke("status");assert st["execution_complete"]
    obs=json.loads((work/"outputs/verify/observation.json").read_text());assert obs["match"]
    result={"execution":st,"observation":obs,"knowledge_records":snapshot["records"],
            "scope":"local deterministic fixture; SELF_REVIEW; no model/user study"}
    return result

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--output",type=Path)
    a=p.parse_args()
    if a.output:
        a.output.mkdir(parents=True,exist_ok=False);result=demo(a.output.resolve())
    else:
        with tempfile.TemporaryDirectory(prefix="cl-demo-") as tmp:result=demo(Path(tmp))
    print(json.dumps(result,ensure_ascii=False,indent=2))
if __name__=="__main__":main()
